# Slop Letter — Paperclip 4-Agent Editorial Team

Ce dossier contient le kit complet prêt à importer dans **Paperclip** sur ton VPS Linux pour piloter la ligne éditoriale de **Slop Letter (`https://slopletter.com`)** sans rien faire tourner sur ton Mac.

## Répartition claire Cloud vs VPS
- **GitHub Actions (déjà actif, 0 €)** : collecte OSINT brute toutes les 6 h (Monid `$0` X + réponses X + Reddit + TinyFish + GitHub + YC + HN + HF Trending + Lobste.rs + Blogs IA).
- **Paperclip sur ton VPS** : jugement éditorial, **vrai test terrain en sandbox** du sujet #1, rédaction bilingue FR/EN en 2 vitesses (1 enquête 400–520 mots + 2 brèves 140–220 mots), suivi **J+30**, et distribution LinkedIn/X + prospection sponsors.
- **Vercel (déjà actif, 0 €)** : héberge `https://slopletter.com` et redéploie automatiquement en ~10 s dès que l’agent Rédacteur pousse sur `main`.

## Contenu du kit
- [org.json](/Users/sebastien/Desktop/Slopletter/paperclip/org.json) — organigramme, horaires (heure de Paris), routage OpenRouter `:free` et connexion MCP `https://slopletter.com/mcp`.
- [setup-vps.sh](/Users/sebastien/Desktop/Slopletter/paperclip/setup-vps.sh) — script d’installation VPS en 1 commande.
- [agents/01-osint-scout.md](/Users/sebastien/Desktop/Slopletter/paperclip/agents/01-osint-scout.md) — **OSINT Scout** (sélection de 5 pépites sourcées).
- [agents/02-tester-challenger.md](/Users/sebastien/Desktop/Slopletter/paperclip/agents/02-tester-challenger.md) — **Tester & Devil’s Advocate** (Kill List + test réel en sandbox).
- [agents/03-editor-writer.md](/Users/sebastien/Desktop/Slopletter/paperclip/agents/03-editor-writer.md) — **Editor-in-Chief & Writer** (ligne édito, rédaction FR/EN, `git push`).
- [agents/04-growth-sponsors.md](/Users/sebastien/Desktop/Slopletter/paperclip/agents/04-growth-sponsors.md) — **Growth & Sponsors** (LinkedIn FR + thread X + top 10 prospects YC/breakout).

## Installation rapide sur ton VPS (3 minutes)
```sh
git clone https://github.com/sebastiendero/slopletter.git ~/slopletter
bash ~/slopletter/paperclip/setup-vps.sh
```

Puis dans l’interface Paperclip :
1. Crée l’entreprise **Slop Letter** pointant sur `~/slopletter`.
2. Connecte le serveur MCP **Streamable HTTP** : `https://slopletter.com/mcp`.
3. Crée les 4 agents à partir de `paperclip/org.json` en collant les prompts de `paperclip/agents/01-*.md` à `04-*.md`.
4. Option recommandée au début : active l’approbation humaine sur l’agent `editor-writer` pour relire/ajuster la Une en 30 secondes avant publication.
