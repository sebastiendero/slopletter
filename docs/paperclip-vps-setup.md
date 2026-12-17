# Kit VPS Paperclip — Rédaction Multi-Agents Slop Letter (`slopletter.com`)

Ce guide permet de faire tourner sur **ton VPS existant (0 € de coût supplémentaire)** une vraie équipe éditoriale Paperclip + **Monid (X + Reddit 24/7)** qui brainstorme, challenge, teste et publie automatiquement sur **`https://slopletter.com`** (Vercel).

---

## 1. Préparer le VPS (5 minutes)

```sh
# 1. Cloner le dépôt et installer Python + Monid CLI
git clone https://github.com/sebastiendero/slopletter.git ~/slopletter
cd ~/slopletter
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
npm install -g @monid-ai/cli

# 2. Authentifier Monid une fois pour toutes sur le VPS (pour X & Reddit 24/7)
monid whoami   # ou suivre la commande de login Monid

# 3. Exporter les variables d'environnement (OpenRouter :free + GitHub)
cat <<'EOF' > ~/.slopletter.env
export OPENROUTER_API_KEY="sk-or-..."
export GITHUB_TOKEN="ghp_..."
export SITE_URL="https://slopletter.com"
EOF
chmod 600 ~/.slopletter.env
```

---

## 2. L'Organigramme de la Rédaction dans Paperclip (5 Agents)

Dans Paperclip, crée une entreprise **« Slop Letter »**, pointe son workspace sur `~/slopletter`, et configure **OpenRouter `:free`** (`openrouter/free` ou `meta-llama/llama-3.3-70b-instruct:free`) + notre MCP **`https://slopletter.com/mcp`**.

| # | Rôle Paperclip | Responsabilité | Outils / Commandes |
|---|---|---|---|
| **1** | **OSINT Scout** *(Veille 24/7)* | Lance `scheduler_daily.py --run-now` (GitHub, YC, HN + commentaires, HF Papers, ArXiv, AI Labs, X & Reddit via Monid), repère les signaux faibles et ouvre un ticket « Candidats du jour ». | `.venv/bin/python scheduler_daily.py --run-now`, MCP `get_osint_signals`, `get_yc_startups` |
| **2** | **Fact-Checker & Testeur** *(Avocat du Diable)* | Lit `docs/EDITORIAL_CHARTER.md` et la Kill List. Vérifie licences, contributeurs, commentaires HN/Reddit, clone les 2 meilleurs repos en sandbox pour tester le quickstart, et tranche **KEEP / SHARPEN / KILL** avec objections obligatoires. | `research_enricher.py`, sandbox git clone, MCP `compare_projects` |
| **3** | **Rédactrice en Chef** *(Editor-in-Chief)* | Lit le débat entre le Scout et le Fact-Checker, sélectionne les **4 sujets équilibrés** (Signal du Matin · Startup YC · Débutant · Expert), définit le fil rouge de l'édition de 6h00 et assigne les angles. | `docs/EDITORIAL_CHARTER.md`, `newsroom.py` |
| **4** | **Plume Aktionnaire** *(Writer FR/EN)* | Rédige les 4 articles bilingues (~180–250 mots, 3 paragraphes : Les faits / Pourquoi ça compte / Le filtre OSINT + test 5 min) en intégrant toutes les objections du Fact-Checker, génère `public_data/daily_issue.json`, puis `git push origin main` → **Vercel déploie `slopletter.com` en 10s**. | `.venv/bin/python public_snapshot.py --src-scout data/scout.db --out-dir public_data --days 14 --fetch-live --newsroom` |
| **5** | **Growth & Sponsors** *(Distribution & Sales)* | Transforme la meilleure confrontation OSINT du matin en 1 thread X + 1 post LinkedIn FR, et sort chaque semaine les 10 startups YC / breakouts les plus chauds à démarcher pour le slot sponsor de `slopletter.com/sponsor`. | `reports/newsroom-*.md`, `public_data/daily_issue.json`, MCP `get_yc_startups` |

---

## 3. Boucle Quotidienne (06h00 Paris)
1. **00h00 / 06h00 / 12h00 / 18h00 :** L'OSINT Scout collecte et met à jour `data/scout.db` (avec Monid X + Reddit actif 24/7).
2. **21h00 (veille) ou 05h00 :** Conférence de rédaction Paperclip (Scout → Fact-Checker → Rédactrice en Chef → Plume). Le compte-rendu du débat est enregistré dans `reports/newsroom-YYYY-MM-DD.md`.
3. **05h45 :** Publication (`git push origin main`) → Vercel met en ligne `https://slopletter.com` automatiquement.
4. **06h00 :** Envoi automatique via Resend (`python broadcast_resend.py --send`).
