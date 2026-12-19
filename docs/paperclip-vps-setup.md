# Kit VPS Paperclip — Rédaction Multi-Agents Slop Letter (`slopletter.com`)

Ce guide permet de faire tourner sur **ton VPS Linux existant (0 € de coût supplémentaire, zéro exécution sur ton Mac)** une équipe éditoriale **Paperclip à 4 agents** branchée sur le serveur MCP **`https://slopletter.com/mcp`** (Streamable HTTP `2025-03-26`) et sur les collecteurs cloud GitHub Actions (**Monid `$0` X + Reddit + TinyFish**, GitHub, YC, HN, HF Trending, Lobste.rs, Blogs IA).

Tous les fichiers prêts à importer (organigramme JSON, 4 prompts système et script d’installation) sont dans [`paperclip/`](../paperclip/README.md).

---

## 1. Préparer le VPS en 1 commande (3 minutes)

```sh
git clone https://github.com/sebastiendero/slopletter.git ~/slopletter
bash ~/slopletter/paperclip/setup-vps.sh
```

Le script :
- crée le `.venv` Python et installe `requirements.txt`,
- installe `@monid-ai/cli` si `npm` est présent,
- initialise `~/.slopletter.env` (`chmod 600`) pour `OPENROUTER_API_KEY`, `MONID_API_KEY` et `GITHUB_TOKEN`,
- exécute les tests offline et vérifie `https://slopletter.com/.well-known/mcp.json`.

Si tu utilises `monid` aussi depuis le VPS :
```sh
source ~/.slopletter.env
monid keys add -k "$MONID_API_KEY" -l main
```

---

## 2. L’organigramme Paperclip (4 agents, zéro bruit)

Défini dans [`paperclip/org.json`](../paperclip/org.json) :

| # | Agent Paperclip | Prompt prêt à coller | Responsabilité |
|---|---|---|---|
| **1** | **OSINT Scout** | `paperclip/agents/01-osint-scout.md` | Lit le Radar via MCP (`get_osint_signals`, `get_yc_startups`) et propose 5 candidats (`hidden_gem`, `cross_world_buzz`, `switching_chatter`, YC). |
| **2** | **Tester & Devil’s Advocate** | `paperclip/agents/02-tester-challenger.md` | Applique la Kill List (`docs/EDITORIAL_CHARTER.md`), vérifie licences/issues/réponses X & Reddit, **clone et teste le candidat #1 en sandbox VPS** et tranche `KEEP / SHARPEN / KILL`. |
| **3** | **Editor-in-Chief & Writer** | `paperclip/agents/03-editor-writer.md` | Tranche la Une (1 enquête 380–520 mots + 2 brèves 140–220 mots), rédige FR/EN sans slop, sauvegarde `reports/newsroom-YYYY-MM-DD.md`, puis `git push origin main` → **Vercel déploie `slopletter.com` en 10 s**. |
| **4** | **Growth & Sponsors** | `paperclip/agents/04-growth-sponsors.md` | Transforme la Une en 1 post LinkedIn FR + 1 thread X prêts à publier et sort chaque mardi 10 prospects YC/breakout pour `https://slopletter.com/fr/sponsor`. |

---

## 3. Rythme automatique (Europe/Paris)

1. **Toutes les 6 h (GitHub Actions cloud)** : `monid_osint.py` (X + réponses X + Reddit + TinyFish, verrouillé à `$0.00`) + `scheduler_daily.py` mettent à jour `public_data/scout.db`.
2. **04h30 – 05h45 (Paperclip VPS)** : Conférence de rédaction (`OSINT Scout` → `Tester & Devil’s Advocate` avec test sandbox → `Editor-in-Chief & Writer` → veto humain optionnel → `git push origin main` → Vercel).
3. **06h00 (GitHub Actions + Resend)** : envoi automatique de l’édition du jour (`broadcast_resend.py --send`).
4. **06h30 (Paperclip VPS)** : `Growth & Sponsors` prépare ton post LinkedIn FR et ton thread X du matin.
5. **Lundi 10h00** : audit **J+30** (*« On vous en avait parlé il y a 30 jours, qu’est-ce que c’est devenu ? »*).
