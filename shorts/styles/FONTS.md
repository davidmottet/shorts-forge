# Polices des sous-titres

(Ce fichier est hors de `fonts/` : libass essaie d ouvrir tout ce qui s y trouve, seuls des .ttf/.otf doivent y rester.)

Polices chargées par `assemble.sh` via l'option `fontsdir` du filtre `subtitles` : pas d'installation sur l'hôte ni dans le runner.
Un style y fait référence par `subtitles.font` (nom de famille, nom complet ou nom PostScript du fichier).

| Fichier | Origine | Licence |
|---|---|---|
| `Nunito-Bold.ttf` | instance statique (wght=700) de `Nunito[wght].ttf`, dépôt googlefonts/nunito, produite avec fontTools `varLib.instancer --update-name-table` ; SHA-256 de la variable : bb55a5ca5c2042335b3991af27c4d0705d0ef41cac6164ac737fd8f2a1e85207 | SIL OFL 1.1 (`styles/OFL-Nunito.txt`) |

DejaVu Sans (repli) vient des paquets `fonts-dejavu-core` de l'hôte et du runner.
