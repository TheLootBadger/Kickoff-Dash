# Kickoff Desk

Football-Dashboard (NFL, College, CFL, AFL, GFL, EFA, AFLE) als PWA für GitHub Pages. GitHub Actions ruft alle 30 Minuten `fetch.py` auf und schreibt `public/data.js`.

## Einrichtung
1. Neues Repository anlegen (z. B. `KickoffDesk`) und alle Dateien hochladen.
   Ordner mit Punkt (`.github`) werden beim Hochladen im Browser oft übersprungen: dann unter „Add file → Create new file“ den Namen `.github/workflows/update.yml` eintippen und den Inhalt hineinkopieren. `.gitignore` ist optional.
2. Settings → Pages → Source: **GitHub Actions**.
3. Actions → „Update data“ → **Run workflow**.

## Anpassen (config.json)
- `teams`: Name, Ligen, `match` (Suchmuster für den Teamnamen in den Quellen), Farbe, Website/Shop, News-Suchbegriff. `newsOnly: true` = keine Spieldaten, nur News.
- `leagues`: Quelle, Tabellenspalten. `champ`/`champYear` sind nur Startwerte: Der Meister wird automatisch ermittelt (Super Bowl, CFP-Finale, Grey Cup, Grand Final, letztes Finale bei GFL/EFA/AFLE) und gemerkt. Nur die GFL 2 hat keine Spieldaten – dort bleibt der Eintrag aus der config.
- `players`: ESPN-Spieler-IDs (aus der URL auf espn.com).

## Quellen
NFL/College: ESPN · CFL: cfl.ca + api.stats.cfl.ca · AFL: Squiggle · GFL/EFA/AFLE: kicker.de · GFL 2: gfl.info · News: Google News.
GFL 2: Tabelle von gfl.info (Spiele lädt gfl.info nur per Skript nach, daher keine Spielliste).
