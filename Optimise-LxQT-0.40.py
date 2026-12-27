#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""
Optimise LxQt : optimiseur post-installation pour Debian Trixie LXQt.

Interface Tkinter/ttk avec menu « Fichier / Aide ».
Lancer avec son compte utilisateur (pas avec sudo) :
    python3 Optimise-LxQT-0.40.py

Fichier facultatif, à placer à côté du script : optimise-lxqt.png (icône).

Auteur  : Christophe Buton
Licence : MIT
"""

import os
import queue
import shlex
import shutil
import subprocess
import threading
import tkinter as tk
import webbrowser
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import messagebox, scrolledtext, simpledialog, ttk


# =============================================================================
# Informations de l'application et apparence
# =============================================================================
@dataclass(frozen=True)
class AppInfo:
    """Informations affichées dans le titre et la fenêtre « À propos »."""

    name: str
    version: str
    author: str
    license: str = "MIT"
    url: str = ""
    description: str = ""
    icon_path: str = ""          # Vide ou illisible : pas d'icône


INFO = AppInfo(
    name="Optimise LxQt",
    version="0.40",
    author="Christophe Buton",
    url="https://github.com/christophebuton/optimise-lxqt",
    description=("Optimiseur post-installation pour Debian Trixie LXQt : "
                 "logiciels, SWAP, polices, économie d'énergie et imprimantes."),
    # Chemin relatif au script, et non au dossier depuis lequel on le lance
    icon_path=str(Path(__file__).resolve().with_name("optimise-lxqt.png")),
)

FONT = ("DejaVu Sans", 12)
FONT_TITLE = ("DejaVu Sans", 16, "bold")
FONT_LINK = ("DejaVu Sans", 12, "underline")
ICON_SIZE = 96     # Taille maximale de l'icône dans « À propos » (pixels)
GRIS = "#555"


# =============================================================================
# Description des commandes
# =============================================================================
@dataclass(frozen=True)
class Commande:
    """Une commande lancée sans shell (liste d'arguments)."""

    args: tuple
    root: bool = True            # True : lancée avec sudo
    entree: str = ""             # Texte envoyé sur l'entrée standard
    paquets: tuple = ()          # Paquets à retirer, filtrés à l'exécution


@dataclass(frozen=True)
class Tache:
    """Une case à cocher : une suite de commandes."""

    id: str
    libelle: str
    description: str
    commandes: tuple             # Commande, ou fonction(log) -> bool
    eula: bool = False           # True : licence à accepter avant de lancer


# « env » transmet la variable malgré le nettoyage d'environnement fait par sudo.
# Lock::Timeout : patiente si un autre gestionnaire de paquets travaille.
APT = ("env", "DEBIAN_FRONTEND=noninteractive", "apt-get",
       "-o", "DPkg::Lock::Timeout=120",
       "-o", "Dpkg::Options::=--force-confdef",
       "-o", "Dpkg::Options::=--force-confold")


def apt(*args):
    """Commande apt-get non interactive."""
    return Commande(APT + args)


def installer(*paquets):
    return apt("install", "-y", *paquets)


def retirer(*paquets):
    """Retrait limité aux paquets réellement installés."""
    return Commande(APT + ("remove", "-y"), paquets=paquets)


def tache_paquet(identifiant, paquet, description):
    """Raccourci pour le cas courant : une tâche = un paquet."""
    return Tache(identifiant, paquet, description, (installer(paquet),))


# Script exécuté en root : ajoute contrib et non-free aux dépôts Debian, au
# format classique (sources.list) comme au format deb822 (debian.sources).
# Relancé plusieurs fois, il ne crée pas de doublon.
SCRIPT_DEPOTS = r'''
import re, shutil, sys
from pathlib import Path

racine = Path(sys.argv[1] if len(sys.argv) > 1 else "/etc/apt")
ligne_deb = re.compile(r"^(deb(?:-src)?\s+(?:\[[^\]]*\]\s+)?\S*debian\S*\s+"
                       r"trixie(?:-[a-z]+)*\s+)([^#\n]*?)([ \t]*(?:#.*)?)$", re.M)

def completer(composants):
    mots = composants.split()
    if "main" in mots:
        mots += [c for c in ("contrib", "non-free") if c not in mots]
    return " ".join(mots)

def bloc_deb822(bloc):
    if not (re.search(r"(?m)^URIs:.*debian", bloc)
            and re.search(r"(?m)^Suites:.*\btrixie", bloc)):
        return bloc
    return re.sub(r"(?m)^(Components:[ \t]*)(.*)$",
                  lambda m: m[1] + completer(m[2]), bloc)

trouve = False
for chemin in (racine / "sources.list", racine / "sources.list.d/debian.sources"):
    if not chemin.is_file():
        continue
    texte = chemin.read_text()
    if chemin.suffix == ".sources":
        nouveau = "".join(map(bloc_deb822, re.split(r"(\n[ \t]*\n)", texte)))
    else:
        nouveau = ligne_deb.sub(lambda m: m[1] + completer(m[2]) + m[3], texte)
    trouve = trouve or "non-free" in nouveau.replace("non-free-firmware", "")
    if nouveau != texte:
        sauvegarde = Path(str(chemin) + ".bak")
        if not sauvegarde.exists():       # On garde la version d'origine
            shutil.copy2(chemin, sauvegarde)
        chemin.write_text(nouveau)
        print("Modifié :", chemin)
    else:
        print("Aucun changement :", chemin)
if not trouve:
    sys.exit("Aucun dépôt Debian Trixie reconnu : rien n'a été activé.")
'''


def renommer_bureau(log):
    """Renomme Desktop en Bureau, contenu compris, sans rien écraser."""
    maison = Path.home()
    ancien, nouveau = maison / "Desktop", maison / "Bureau"
    nouveau.mkdir(exist_ok=True)

    restes = []
    if ancien.is_dir() and not ancien.is_symlink():
        for element in ancien.iterdir():
            cible = nouveau / element.name
            if cible.exists() or cible.is_symlink():
                restes.append(element.name)
            else:
                shutil.move(str(element), str(cible))
        if not restes:
            ancien.rmdir()

    # Déclare le nouveau dossier auprès du bureau (format XDG)
    config = maison / ".config" / "user-dirs.dirs"
    config.parent.mkdir(exist_ok=True)
    lignes = config.read_text().splitlines() if config.exists() else []
    lignes = [l for l in lignes if not l.startswith("XDG_DESKTOP_DIR=")]
    lignes.append('XDG_DESKTOP_DIR="$HOME/Bureau"')
    config.write_text("\n".join(lignes) + "\n")

    log("sortie", f"Dossier du bureau : {nouveau}")
    if restes:
        log("err", "Déjà présents dans Bureau, laissés dans Desktop : "
                   + ", ".join(restes))
    return not restes


# =============================================================================
# Tâches regroupées par catégorie (un onglet par catégorie)
# =============================================================================
SWAPPINESS = "/etc/sysctl.d/90-swappiness.conf"

TACHES = {
    "Système": (
        Tache("sys_base", "Installer logiciels système",
              "Installe plasma-discover, htop, gnome-disk-utility et xarchiver.",
              (installer("plasma-discover", "htop", "gnome-disk-utility",
                         "xarchiver"),)),
        Tache("sys_swap", "Configurer le SWAP (swappiness=1)",
              "Réduit l'utilisation du SWAP (appliqué immédiatement).",
              (Commande(("tee", SWAPPINESS), entree="vm.swappiness=1\n"),
               Commande(("sysctl", "-p", SWAPPINESS)))),
        Tache("sys_remove", "Supprimer les logiciels inutiles",
              "Désinstalle qpdfview, kdeconnect, feathernotes, hexchat, "
              "meteo-qt et xsane, puis nettoie les paquets résiduels.",
              (retirer("qpdfview", "kdeconnect", "feathernotes", "hexchat",
                       "meteo-qt", "xsane"),
               apt("autoremove", "-y"),
               apt("purge", "-y", "~c"))),
    ),
    "Graphisme": (
        tache_paquet("graph_kolourpaint", "kolourpaint",
                     "Éditeur d'images simple (remplaçant de Paint)."),
        tache_paquet("graph_gimp", "gimp", "Éditeur d'images avancé."),
    ),
    "Son et vidéo": (
        tache_paquet("av_openshot", "openshot-qt",
                     "Éditeur vidéo. Pensez à régler l'accélération "
                     "matérielle en « VA API »."),
        tache_paquet("av_vlc", "vlc", "Lecteur multimédia polyvalent."),
        tache_paquet("av_handbrake", "handbrake", "Transcodeur vidéo."),
        tache_paquet("av_audacious", "audacious", "Lecteur audio léger."),
        tache_paquet("av_vokoscreen", "vokoscreen-ng",
                     "Outil de capture d'écran vidéo."),
    ),
    "Systèmes de fichiers": (
        tache_paquet("fs_f2fs", "f2fs-tools",
                     "Outils pour le système de fichiers F2FS."),
        tache_paquet("fs_xfs", "xfsprogs",
                     "Outils pour le système de fichiers XFS."),
        tache_paquet("fs_btrfs", "btrfs-progs",
                     "Outils pour le système de fichiers Btrfs."),
    ),
    "Logiciels divers": (
        tache_paquet("misc_xscreensaver", "xscreensaver-gl",
                     "Économiseur d'écran OpenGL."),
        tache_paquet("misc_nextcloud", "nextcloud-desktop",
                     "Client de synchronisation Nextcloud."),
        tache_paquet("misc_xfburn", "xfburn",
                     "Graveur de CD/DVD pour Xfce (fonctionne sous LXQt)."),
        tache_paquet("misc_okular", "okular",
                     "Visionneuse de documents PDF/EPUB."),
        tache_paquet("misc_kcalc", "kcalc", "Calculatrice scientifique."),
        tache_paquet("misc_kompare", "kompare",
                     "Outil de comparaison de fichiers (diff graphique)."),
    ),
    "Polices Microsoft": (
        Tache("fonts_contrib", "Activer contrib et non-free",
              "Active les dépôts contrib et non-free (avec sauvegarde .bak).",
              (Commande(("python3", "-c", SCRIPT_DEPOTS)), apt("update"))),
        Tache("fonts_ms", "Installer ttf-mscorefonts-installer",
              "Installe les polices Microsoft (licence EULA à accepter).",
              (Commande(("debconf-set-selections",),
                        entree="ttf-mscorefonts-installer "
                               "msttcorefonts/accepted-mscorefonts-eula "
                               "select true\n"),
               installer("ttf-mscorefonts-installer")),
              eula=True),
    ),
    "Économie d'énergie": (
        Tache("tlp", "Installer et vérifier TLP",
              "Installe TLP pour économiser la batterie.",
              (installer("tlp"), Commande(("tlp-stat", "-s")))),
    ),
    "Dossier Bureau": (
        Tache("bureau", "Renommer Desktop en Bureau",
              "Renomme le dossier Desktop en Bureau, avec son contenu. "
              "Une reconnexion est conseillée.",
              (renommer_bureau,)),
    ),
    "Imprimantes": (
        Tache("epson", "Installer pilote Epson (escpr) et retirer airscan",
              "Installe le pilote Epson et retire sane-airscan (lent).",
              (installer("printer-driver-escpr"), retirer("sane-airscan"))),
        Tache("brother", "Installer pilote Brother (brlaser)",
              "Installe le pilote Brother brlaser.",
              (installer("printer-driver-brlaser"),)),
    ),
}


# =============================================================================
# Menu « Fichier / Aide » et fenêtre « À propos »
# =============================================================================
class StandardMenu:
    """Barre de menus, raccourci Ctrl+Q, icône et fenêtre « À propos ».

    can_quit : fonction appelée avant de fermer ; False annule la fermeture.
    """

    def __init__(self, root, info, can_quit=None):
        self.root = root
        self.info = info
        self.can_quit = can_quit
        self.about_window = None

        self.icon = self._load_icon()
        if self.icon:
            # True : l'icône s'applique aussi aux fenêtres secondaires
            root.iconphoto(True, self.icon)

        self._build_menu()
        root.protocol("WM_DELETE_WINDOW", self.quit)

    def _load_icon(self):
        """Charge l'icône ; renvoie None si elle est absente ou illisible."""
        if not self.info.icon_path:
            return None
        try:
            return tk.PhotoImage(master=self.root, file=self.info.icon_path)
        except tk.TclError:
            return None

    def _build_menu(self):
        menubar = tk.Menu(self.root, font=FONT)

        fichier = tk.Menu(menubar, tearoff=False, font=FONT)
        fichier.add_command(label="Quitter", accelerator="Ctrl+Q",
                            command=self.quit)
        menubar.add_cascade(label="Fichier", menu=fichier)

        aide = tk.Menu(menubar, tearoff=False, font=FONT)
        aide.add_command(label="À propos...", command=self.show_about)
        menubar.add_cascade(label="Aide", menu=aide)

        self.root.config(menu=menubar)
        for sequence in ("<Control-q>", "<Control-Q>"):   # Verr. maj. compris
            self.root.bind_all(sequence, lambda _e: self.quit())

    def quit(self):
        """Ferme l'application, sauf si can_quit s'y oppose."""
        if self.can_quit and not self.can_quit():
            return
        self.root.destroy()

    def show_about(self):
        """Affiche (ou ramène au premier plan) la fenêtre « À propos »."""
        if self.about_window and self.about_window.winfo_exists():
            self.about_window.lift()
            self.about_window.focus_set()
            return

        info = self.info
        win = self.about_window = tk.Toplevel(self.root)
        win.title("À propos de " + info.name)
        win.resizable(False, False)
        win.transient(self.root)

        body = ttk.Frame(win, padding=20)
        body.pack(fill="both", expand=True)

        def add_label(text, font=FONT, **pack_options):
            ttk.Label(body, text=text, font=font, wraplength=420,
                      justify="center").pack(**pack_options)

        if self.icon:
            # Réduction par un facteur entier (arrondi supérieur) si nécessaire
            largest = max(self.icon.width(), self.icon.height())
            small = self.icon.subsample(max(1, -(-largest // ICON_SIZE)))
            label = ttk.Label(body, image=small)
            label.image = small      # Référence conservée, sinon image effacée
            label.pack(pady=(0, 10))

        add_label(info.name, FONT_TITLE)
        add_label("Version " + info.version, pady=(0, 10))
        add_label(info.description, pady=(0, 10))
        add_label("Auteur : " + info.author)
        add_label("Licence : " + info.license)

        if info.url:                 # Lien cliquable, sous la licence
            link = ttk.Label(body, text=info.url, font=FONT_LINK,
                             foreground="#0563c1", cursor="hand2")
            link.pack(pady=(8, 0))
            link.bind("<Button-1>", lambda _e: webbrowser.open(info.url))

        close = ttk.Button(body, text="Fermer", command=win.destroy)
        close.pack(pady=(15, 0))
        close.focus_set()
        win.bind("<Escape>", lambda _e: win.destroy())
        win.bind("<Return>", lambda _e: win.destroy())


# =============================================================================
# Application principale
# =============================================================================
class Optimiseur(tk.Tk):
    def __init__(self):
        # className : nom de l'application pour le gestionnaire de fenêtres
        super().__init__(className="Optimise-lxqt")
        self.title(f"{INFO.name} {INFO.version} - Debian Trixie")
        self.geometry("1100x760")
        self.minsize(900, 600)

        self.messages = queue.Queue()      # Thread de travail -> interface
        self.arret = threading.Event()     # Demande d'arrêt
        self.en_cours = False
        self.mot_de_passe = None           # None : sudo sans mot de passe
        self.variables = {}                # id de tâche -> BooleanVar
        self.verrouillables = []           # Widgets grisés pendant l'exécution

        ttk.Style(self).theme_use("clam")
        StandardMenu(self, INFO, can_quit=self._peut_quitter)
        self._construire_interface()
        self.after(100, self._traiter_messages)

    # --- Construction de l'interface -----------------------------------------
    def _construire_interface(self):
        cadre = ttk.Frame(self, padding=10)
        cadre.pack(fill="both", expand=True)
        cadre.columnconfigure(0, weight=1)
        cadre.rowconfigure(1, weight=3)    # Onglets
        cadre.rowconfigure(2, weight=2)    # Journal

        barre = ttk.Frame(cadre)
        barre.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        tout = ttk.Button(barre, text="▶ Tout exécuter (toutes catégories)",
                          command=self._executer_tout)
        tout.pack(side="left", padx=3)
        self.verrouillables.append(tout)
        self.btn_arret = ttk.Button(barre, text="■ Arrêter",
                                    command=self._arreter, state="disabled")
        self.btn_arret.pack(side="left", padx=3)
        ttk.Button(barre, text="🧹 Effacer le journal",
                   command=self._effacer_journal).pack(side="left", padx=3)
        self.lbl_statut = ttk.Label(barre, text="Prêt.", foreground="green")
        self.lbl_statut.pack(side="right")

        onglets = ttk.Notebook(cadre)
        onglets.grid(row=1, column=0, sticky="nsew")
        for categorie, taches in TACHES.items():
            page = ttk.Frame(onglets, padding=10)
            onglets.add(page, text=categorie)
            self._construire_onglet(page, categorie, taches)

        boite = ttk.LabelFrame(cadre, text="Journal d'exécution", padding=5)
        boite.grid(row=2, column=0, sticky="nsew", pady=(8, 0))
        self.journal = scrolledtext.ScrolledText(
            boite, height=8, wrap="word", font=("Monospace", 9),
            state="disabled")
        self.journal.pack(fill="both", expand=True)
        for tag, couleur in (("cmd", "#0a58ca"), ("ok", "#198754"),
                             ("err", "#dc3545"), ("info", "#6c757d")):
            self.journal.tag_config(tag, foreground=couleur)

    def _construire_onglet(self, page, categorie, taches):
        """Liste défilante des tâches, compteur et bouton d'exécution."""
        # La barre du bas est placée en premier pour rester toujours visible
        bas = ttk.Frame(page)
        bas.pack(side="bottom", fill="x", pady=(8, 0))

        canevas = tk.Canvas(page, highlightthickness=0, height=100,
                            background=ttk.Style(self).lookup("TFrame",
                                                              "background"))
        ascenseur = ttk.Scrollbar(page, orient="vertical",
                                  command=canevas.yview)
        liste = ttk.Frame(canevas)
        fenetre = canevas.create_window((0, 0), window=liste, anchor="nw")
        canevas.configure(yscrollcommand=ascenseur.set)
        ascenseur.pack(side="right", fill="y")
        canevas.pack(side="left", fill="both", expand=True)
        liste.bind("<Configure>", lambda _e: canevas.configure(
            scrollregion=canevas.bbox("all")))
        canevas.bind("<Configure>", lambda e: canevas.itemconfigure(
            fenetre, width=e.width))

        def molette(event):
            """Défilement à la molette, seulement si la liste dépasse."""
            if liste.winfo_height() > canevas.winfo_height():
                canevas.yview_scroll(-1 if event.num == 4 else 1, "units")

        compteur = ttk.Label(bas, foreground=GRIS)
        compteur.pack(side="left")

        def compter(*_):
            cochees = sum(self.variables[t.id].get() for t in taches)
            compteur.configure(
                text=f"{cochees}/{len(taches)} tâche(s) cochée(s)")

        surfaces = [canevas, liste]
        for tache in taches:
            ligne = ttk.Frame(liste)
            ligne.pack(fill="x", pady=4)
            variable = tk.BooleanVar(value=True)
            variable.trace_add("write", compter)
            self.variables[tache.id] = variable
            case = ttk.Checkbutton(ligne, text=tache.libelle,
                                   variable=variable)
            case.pack(side="left", anchor="n")
            texte = ttk.Label(ligne, text=tache.description, foreground=GRIS,
                              wraplength=520)
            texte.pack(side="left", padx=(16, 4))
            self.verrouillables.append(case)
            surfaces += [ligne, case, texte]
        for widget in surfaces:
            widget.bind("<Button-4>", molette)
            widget.bind("<Button-5>", molette)

        bouton = ttk.Button(
            bas, text=f"▶ Exécuter les tâches cochées de « {categorie} »",
            command=partial(self._executer_categorie, categorie))
        bouton.pack(side="right")
        self.verrouillables.append(bouton)
        compter()

    # --- Journal -------------------------------------------------------------
    def _log(self, texte, tag=None):
        self.journal.configure(state="normal")
        self.journal.insert("end", texte + "\n", tag or ())
        self.journal.see("end")
        self.journal.configure(state="disabled")

    def _effacer_journal(self):
        self.journal.configure(state="normal")
        self.journal.delete("1.0", "end")
        self.journal.configure(state="disabled")

    def _poster(self, tag, texte):
        """Envoi d'un message depuis le thread de travail."""
        self.messages.put((tag, texte))

    def _traiter_messages(self):
        """Seul le thread principal modifie l'interface."""
        try:
            # 200 messages au plus par passage : l'interface reste réactive
            for _ in range(200):
                tag, texte = self.messages.get_nowait()
                if tag == "fin":
                    self._fin_execution(texte)
                else:
                    self._log(texte, tag)
        except queue.Empty:
            pass
        self.after(100, self._traiter_messages)

    # --- Préparation d'une exécution (thread principal) ----------------------
    def _executer_categorie(self, categorie):
        self._preparer(TACHES[categorie], f"de « {categorie} »")

    def _executer_tout(self):
        toutes = [t for groupe in TACHES.values() for t in groupe]
        self._preparer(toutes, "sur l'ensemble des catégories")

    def _preparer(self, taches, portee):
        """Confirmation, licence, mot de passe, puis lancement."""
        if self.en_cours:
            return
        choisies = [t for t in taches if self.variables[t.id].get()]
        if not choisies:
            messagebox.showinfo("Rien à faire", "Aucune tâche cochée.")
            return
        if not messagebox.askyesno(
                "Confirmation",
                f"Exécuter {len(choisies)} tâche(s) {portee} ?"):
            return
        if any(t.eula for t in choisies) and not messagebox.askyesno(
                "Licence Microsoft",
                "Les polices Microsoft sont soumises à une licence (EULA).\n"
                "L'acceptez-vous ?\n\n"
                "Non : les polices ne seront pas installées."):
            choisies = [t for t in choisies if not t.eula]
            if not choisies:
                return
        besoin_root = any(isinstance(c, Commande) and c.root
                          for t in choisies for c in t.commandes)
        if besoin_root and not self._authentifier():
            return

        self.en_cours = True
        self.arret.clear()
        self._verrouiller(True)
        self.lbl_statut.configure(text="Exécution en cours…",
                                  foreground="orange")
        threading.Thread(target=self._sequence, args=(choisies,),
                         daemon=True).start()

    def _authentifier(self):
        """Vérifie les droits sudo ; demande le mot de passe si nécessaire."""
        self.mot_de_passe = None
        # -k ignore un ancien jeton, -n interdit toute question
        if self._sudo_ok(["sudo", "-k", "-n", "true"], ""):
            return True
        while True:
            saisie = simpledialog.askstring(
                "Authentification", "Mot de passe sudo :", show="*",
                parent=self)
            if saisie is None:
                return False
            if self._sudo_ok(["sudo", "-k", "-S", "-p", "", "true"],
                             saisie + "\n"):
                self.mot_de_passe = saisie
                return True
            messagebox.showerror(
                "Échec", "Mot de passe refusé, ou compte sans droits sudo.")

    @staticmethod
    def _sudo_ok(args, entree):
        try:
            return subprocess.run(args, input=entree, text=True,
                                  capture_output=True,
                                  timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _verrouiller(self, actif):
        for widget in self.verrouillables:
            widget.state(["disabled" if actif else "!disabled"])
        self.btn_arret.state(["!disabled" if actif else "disabled"])

    # --- Exécution (thread de travail) ---------------------------------------
    def _sequence(self, taches):
        echecs = []
        try:
            for tache in taches:
                if self.arret.is_set():
                    break
                self._poster("info", f"\n=== {tache.libelle} ===")
                for commande in tache.commandes:
                    if self.arret.is_set():
                        break
                    if not self._executer(commande):
                        echecs.append(tache.libelle)
                        break            # La suite de la tâche est abandonnée
        finally:
            self._poster("fin", echecs)

    def _executer(self, commande):
        """Lance une commande ; renvoie True en cas de succès."""
        try:
            if callable(commande):
                return commande(self._poster)

            args = list(commande.args)
            if commande.paquets:
                presents = [p for p in commande.paquets if self._installe(p)]
                if not presents:
                    self._poster("sortie", "Rien à retirer : "
                                 + ", ".join(commande.paquets))
                    return True
                args += presents

            # Le journal montre une version courte et lisible de la commande
            visible = shlex.join("<script>" if "\n" in a else a for a in args)
            self._poster("cmd", ("# " if commande.root else "$ ") + visible)

            entree = commande.entree
            if commande.root:
                if self.mot_de_passe is None:
                    args = ["sudo", "-n"] + args
                else:
                    # -k oblige sudo à lire le mot de passe à chaque fois, qui
                    # ne peut donc pas finir dans l'entrée de la commande
                    args = ["sudo", "-k", "-S", "-p", ""] + args
                    entree = self.mot_de_passe + "\n" + entree

            with subprocess.Popen(
                    args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True,
                    errors="replace") as processus:
                try:
                    processus.stdin.write(entree)
                    processus.stdin.close()
                except BrokenPipeError:
                    pass
                for ligne in processus.stdout:
                    self._poster("sortie", ligne.rstrip("\n"))
            code = processus.returncode
            if code == 0:
                self._poster("ok", "↳ Terminé (code 0)")
            else:
                self._poster("err", f"↳ Échec (code {code})")
            return code == 0
        except Exception as erreur:      # Signalé dans le journal
            self._poster("err", f"Erreur : {erreur}")
            return False

    @staticmethod
    def _installe(paquet):
        resultat = subprocess.run(
            ["dpkg-query", "-W", "-f=${db:Status-Status}", paquet],
            capture_output=True, text=True)
        return resultat.stdout == "installed"

    # --- Arrêt, fin et fermeture ---------------------------------------------
    def _arreter(self):
        """Arrêt propre : interrompre apt risquerait d'abîmer dpkg."""
        self.arret.set()
        self.btn_arret.state(["disabled"])
        self.lbl_statut.configure(text="Arrêt après la commande en cours…")
        self._log("⏹ Arrêt demandé : la commande en cours va se terminer.",
                  "info")

    def _fin_execution(self, echecs):
        self.en_cours = False
        self.mot_de_passe = None         # Oublié dès la fin
        self._verrouiller(False)
        if echecs:
            self._log("\n⚠ Échec de : " + ", ".join(echecs), "err")
            self.lbl_statut.configure(text=f"Terminé avec {len(echecs)} "
                                           "échec(s).", foreground="#dc3545")
        else:
            texte = ("Séquence interrompue." if self.arret.is_set()
                     else "Séquence terminée.")
            self._log("\n" + texte, "info")
            self.lbl_statut.configure(text=texte, foreground="green")

    def _peut_quitter(self):
        """Refuse de fermer tant qu'une installation est en cours."""
        if not self.en_cours:
            return True
        messagebox.showwarning(
            "Exécution en cours",
            "Une opération est en cours.\nCliquez sur « Arrêter » et attendez "
            "la fin de la commande avant de quitter.")
        return False


def main():
    # Lancé en root, « Bureau » viserait /root au lieu du dossier utilisateur
    if os.geteuid() == 0:
        racine = tk.Tk()
        racine.withdraw()
        messagebox.showerror(
            INFO.name,
            "Lancez ce programme avec votre compte utilisateur, sans sudo.\n"
            "Le mot de passe sera demandé au moment voulu.")
        racine.destroy()
        return
    Optimiseur().mainloop()


if __name__ == "__main__":
    main()
