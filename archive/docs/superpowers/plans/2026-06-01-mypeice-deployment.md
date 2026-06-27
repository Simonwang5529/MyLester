# MYPEICE Deployment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Review MYPEICE for production readiness, push to GitHub, and deploy as a live website accessible to users.

**Architecture:** 
1. **Review Phase** - Validate code quality, security, and completeness (tests, configs, docs)
2. **GitHub Phase** - Clean up repo, make initial commit, push to GitHub with proper documentation
3. **Deployment Phase** - Choose hosting platform (Railway recommended for simplicity), configure environment, deploy live

**Tech Stack:** FastAPI/uvicorn backend, Pydantic validation, SQLite storage, Anthropic/OpenAI APIs, yfinance integration, Schwab broker SDK

---

## Phase 1: Code Review & Pre-Deployment Audit

### Task 1: Security Audit

**Files:**
- Review: `src/mypeice/api/main.py`
- Review: `src/mypeice/agents/investment/broker_integration.py`
- Review: `.env.example`
- Check: `.gitignore`

- [ ] **Step 1: Verify no hardcoded secrets**

Run:
```bash
cd /Users/simonwang/Desktop/MYPEICE
grep -r "ANTHROPIC_API_KEY\|OPENAI_API_KEY\|SCHWAB\|password\|secret" src/ --include="*.py" | grep -v "os.getenv\|getenv\|environ" || echo "No hardcoded secrets found"
```

Expected: Only `os.getenv()` references, no literal values

- [ ] **Step 2: Check .env is in .gitignore**

Run:
```bash
cat .gitignore | grep "\.env"
```

Expected: `.env` is in the ignore list (`.env.example` should be committed)

- [ ] **Step 3: Verify CORS/security headers**

Read: `src/mypeice/api/main.py` (lines 1-150)

Look for:
- Any `CORSMiddleware` configuration
- Environment-based CORS settings for production vs dev
- Security headers

**Finding:** If CORS is not configured, add a note that this must be configured before deployment

- [ ] **Step 4: Document secrets needed**

Create/update: `.env.production.example` with all required production variables:

```bash
# Copy .env.example and add production-specific vars
cat > .env.production.example << 'EOF'
APP_ENV=production

# API Keys (required)
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...

# Request Configuration
REQUEST_TIMEOUT_SECONDS=8

# Schwab Broker Integration (optional)
SCHWAB_USE_REAL=0
SCHWAB_APP_KEY=
SCHWAB_APP_SECRET=
SCHWAB_CALLBACK_URL=https://yourdomain.com/investment/broker/schwab/auth/callback

# Database (if using remote DB)
DATABASE_URL=

# Deployment Platform (set during deploy)
PORT=8000
EOF
```

- [ ] **Step 5: Commit security review**

```bash
git add .env.production.example
git commit -m "docs: add production environment example with security notes"
```

---

### Task 2: Dependency & Test Verification

**Files:**
- Review: `pyproject.toml`
- Run: `tests/`
- Review: `README.md`

- [ ] **Step 1: Install project in editable mode with dev dependencies**

Run:
```bash
cd /Users/simonwang/Desktop/MYPEICE
python -m venv .venv-test  # Create fresh venv for clean test
source .venv-test/bin/activate
pip install -e '.[dev]'
```

Expected: All dependencies install without errors

- [ ] **Step 2: Run full test suite**

Run:
```bash
pytest tests/ -v --tb=short
```

Expected: All tests pass. If any fail, document failures and skip deployment until resolved.

- [ ] **Step 3: Run linting and type checking**

Run:
```bash
ruff check src/ tests/
mypy src/ --strict --no-implicit-reexport
```

Expected: No critical errors. Warnings are OK but should be reviewed.

- [ ] **Step 4: Check for missing dependencies in pyproject.toml**

Verify these are included (needed for features in README):
- `fastapi` ✓
- `uvicorn` ✓
- `anthropic` ✓ (required for data chat)
- `openai` ✓ (required for investment agents)
- `yfinance` ✓ (required for price quotes)
- `sqlalchemy` or similar if using DB (check imports in broker_integration.py)

**If any imports in code are not in pyproject.toml:**
Add them: Edit `pyproject.toml` and add to `dependencies` list

- [ ] **Step 5: Verify CLI works**

Run:
```bash
python -m mypeice.cli --help
```

Expected: Help text displays with all commands

- [ ] **Step 6: Commit clean test state**

```bash
git add pyproject.toml  # Only if updated
git commit -m "test: verify all tests pass and dependencies complete" || echo "No changes to commit"
```

---

### Task 3: Documentation Completeness

**Files:**
- Update: `README.md`
- Create: `DEPLOYMENT.md`
- Create: `CONTRIBUTING.md` (optional)

- [ ] **Step 1: Enhance README with deployment info**

Edit `README.md` and add at the end:

```markdown

## Deployment

### Production Deployment

See [DEPLOYMENT.md](DEPLOYMENT.md) for production deployment instructions.

### Local Testing Before Deploy

```bash
# Set up environment
export ANTHROPIC_API_KEY=sk-ant-...
export OPENAI_API_KEY=sk-...
source .venv/bin/activate

# Test the API locally
uvicorn mypeice.api.main:app --reload --port 8000

# Visit http://127.0.0.1:8000/ to access the dashboard
```

### Environment Variables

- **ANTHROPIC_API_KEY**: Required for data finding via Claude
- **OPENAI_API_KEY**: Required for investment agent features
- **SCHWAB_USE_REAL**: Set to 1 only after OAuth succeeds (defaults to mock broker)
- **APP_ENV**: Set to `production` in deployed environment

For full list, see `.env.production.example`.

## License

[Add license here - MIT, Apache, etc.]

## Support

For issues and questions, open a GitHub issue or contact [your email].
```

- [ ] **Step 2: Create DEPLOYMENT.md**

Create: `DEPLOYMENT.md`

```markdown
# MYPEICE Production Deployment Guide

## Quick Start (Railway)

Railway is recommended for fastest deployment. Alternative platforms: Heroku, Render, AWS, Fly.io

### Prerequisites

1. GitHub account with MYPEICE repo
2. Railway account (free tier available)
3. Environment variables prepared

### Steps

1. **Connect GitHub to Railway**
   - Go to https://railway.app
   - Sign in with GitHub
   - Click "New Project" → "Deploy from GitHub repo"
   - Select your MYPEICE repository

2. **Configure Environment Variables in Railway**

   Set these in Railway dashboard:
   ```
   ANTHROPIC_API_KEY=sk-ant-...
   OPENAI_API_KEY=sk-...
   APP_ENV=production
   SCHWAB_USE_REAL=0  # Keep 0 unless Schwab is configured
   PORT=8000
   ```

3. **Deploy**
   - Railway auto-deploys on GitHub push
   - Monitor logs in Railway dashboard
   - Visit your app at the provided railway.app domain

## Alternative Platforms

### Render

1. Go to https://render.com
2. Connect GitHub → New → Web Service
3. Select MYPEICE repository
4. Set build command: `pip install -e .`
5. Set start command: `uvicorn mypeice.api.main:app --host 0.0.0.0 --port $PORT`
6. Add environment variables (same as Railway)
7. Deploy

### AWS (Elastic Beanstalk)

1. Install AWS CLI
2. Create `platform_hooks/predeploy/01_setup.sh`:
   ```bash
   #!/bin/sh
   pip install -e .
   ```
3. Deploy: `eb create mypeice-env && eb deploy`

## Post-Deployment Testing

After deploy:

```bash
# Test API is up
curl https://your-deployed-url.com/docs

# Test data chat endpoint
curl -X POST https://your-deployed-url.com/data/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"California air quality 2023"}'

# Test portfolio endpoint
curl https://your-deployed-url.com/investment/portfolio/summary
```

## Monitoring

- Check application logs in your platform's dashboard
- Monitor error rates and response times
- Set up alerts for critical errors

## Updating Production

```bash
git push origin main  # Triggers auto-deploy on Railway/Render
```

## Database

By default, MYPEICE uses SQLite (`~/.mypeice/investment_agent.sqlite3`). For production with multiple instances:
- Option 1: Use platform's persistent file storage
- Option 2: Migrate to PostgreSQL (update connection string in config)

## Troubleshooting

**App won't start:**
- Check environment variables are set correctly
- Review platform logs for Python errors
- Verify Python 3.10+ is used

**API calls failing:**
- Verify ANTHROPIC_API_KEY and OPENAI_API_KEY are valid
- Check rate limits on API providers
- Review response codes in logs

**Schwab integration issues:**
- Keep SCHWAB_USE_REAL=0 unless fully configured
- Mock broker works out of the box for development
```

- [ ] **Step 3: Commit documentation**

```bash
git add README.md DEPLOYMENT.md
git commit -m "docs: add production deployment guide and environment setup"
```

---

## Phase 2: GitHub Setup & Initial Commit

### Task 4: Clean Up & Prepare Repository

**Files:**
- Clean: `.DS_Store`, `__pycache__`, `.local/`, `.mypy_cache/`, `.pytest_cache/`, `.ruff_cache/`
- Review: `.gitignore`

- [ ] **Step 1: Remove macOS system files**

Run:
```bash
cd /Users/simonwang/Desktop/MYPEICE
find . -name ".DS_Store" -delete
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
echo ".DS_Store removed"
```

- [ ] **Step 2: Update .gitignore to exclude cache/artifacts**

Edit: `.gitignore`

Current content:
```
.DS_Store
```

Replace with:
```
# Python
__pycache__/
*.py[cod]
*$py.class
*.so
.Python
build/
develop-eggs/
dist/
downloads/
eggs/
.eggs/
lib/
lib64/
parts/
sdist/
var/
wheels/
*.egg-info/
.installed.cfg
*.egg

# Virtual Environments
.venv
.venv-*
env/
venv/

# IDE
.vscode/
.idea/
*.swp
*.swo
*~
.DS_Store

# Testing & Coverage
.pytest_cache/
.coverage
htmlcov/
.mypy_cache/
.ruff_cache/

# Environment
.env
.env.local
.env.*.local

# Local data
.local/
*.sqlite3
mypeice.db
*.db

# Logs
*.log
logs/

# OS
.DS_Store
Thumbs.db
```

- [ ] **Step 3: Stage all clean files**

Run:
```bash
git status
```

Should show:
- Modified: `.gitignore`
- Deleted: `.DS_Store` (and cache dirs already removed)
- Untracked: Only source code, docs, tests, and config

- [ ] **Step 4: Create initial commit**

Run:
```bash
git add .gitignore
git commit -m "chore: update gitignore for Python/IDE artifacts"
```

---

### Task 5: GitHub Repository Creation & Push

**Files:**
- New: `.github/workflows/` (optional - for CI/CD)
- Push: All uncommitted files to GitHub

- [ ] **Step 1: Commit remaining code**

Run:
```bash
git status
```

If untracked files shown, stage them:

```bash
git add src/ tests/ docs/ scripts/ README.md pyproject.toml pre-commit-config.yaml .env.example .env.production.example DEPLOYMENT.md
git commit -m "feat: initial MYPEICE release with data finder and investment agent"
```

- [ ] **Step 2: Create GitHub repository**

Go to https://github.com/new and create:
- **Repository name:** `mypeice` (or `MYPEICE`, depending on preference)
- **Description:** "Natural-language dataset finder and investment portfolio management agent"
- **Public** (so it can be deployed)
- **Do NOT initialize with README** (we already have one)

Copy the repository URL (e.g., `https://github.com/simonwang5529E/mypeice.git`)

- [ ] **Step 3: Add GitHub remote and push**

Run:
```bash
git remote add origin https://github.com/simonwang5529E/mypeice.git
git branch -M main
git push -u origin main
```

Expected: All commits pushed, `main` branch set as upstream

- [ ] **Step 4: Verify on GitHub**

Visit `https://github.com/simonwang5529E/mypeice` and verify:
- All files are visible
- `.env` is NOT visible (in .gitignore ✓)
- `.local/`, `__pycache__/` are NOT visible
- README displays correctly

---

## Phase 3: Production Deployment

### Task 6: Choose & Configure Hosting Platform

**Recommendation: Railway** (simplest for this project)

- [ ] **Step 1: Set up Railway account**

Go to https://railway.app
- Sign in with GitHub
- Grant permission to access repositories

- [ ] **Step 2: Create new Railway project**

In Railway dashboard:
- Click "New Project"
- Select "Deploy from GitHub repo"
- Search for and select `mypeice`
- Railway auto-detects Python + guesses `uvicorn`

- [ ] **Step 3: Configure build settings**

In Railway project settings:
- **Build command:** Leave blank or set to `pip install -e .`
- **Start command:** 
  ```
  uvicorn mypeice.api.main:app --host 0.0.0.0 --port $PORT
  ```
- **Python version:** 3.11 or 3.12

- [ ] **Step 4: Add environment variables**

In Railway, go to Variables tab and add:

```
ANTHROPIC_API_KEY=<your-key>
OPENAI_API_KEY=<your-key>
APP_ENV=production
SCHWAB_USE_REAL=0
REQUEST_TIMEOUT_SECONDS=8
```

⚠️ **Get API keys:**
- Anthropic: https://console.anthropic.com/
- OpenAI: https://platform.openai.com/

- [ ] **Step 5: Deploy**

Railway auto-deploys. Monitor:
- Click "Deployments" tab
- Watch logs for "Listening on 0.0.0.0:xxxx"
- App is live when you see "Uvicorn running"

- [ ] **Step 6: Get deployment URL**

In Railway project:
- Click "Generate Domain"
- Copy the provided URL (e.g., `mypeice-production-abc123.railway.app`)

---

### Task 7: Verify Deployed Application

**URL:** `https://<your-railway-domain>`

- [ ] **Step 1: Test dashboard loads**

Visit: `https://<your-railway-domain>/`

Expected: Web dashboard displays (it's served from `src/mypeice/web/index.html`)

- [ ] **Step 2: Test API documentation**

Visit: `https://<your-railway-domain>/docs`

Expected: FastAPI Swagger docs page loads showing all endpoints

- [ ] **Step 3: Test data chat endpoint**

Run:
```bash
curl -X POST "https://<your-railway-domain>/data/chat" \
  -H "Content-Type: application/json" \
  -d '{"message":"California air quality 2023-2024"}'
```

Expected: 200 response with parsed intent and candidate datasets

- [ ] **Step 4: Test investment endpoints**

Run:
```bash
curl "https://<your-railway-domain>/investment/price/AAPL"
```

Expected: 200 response with current stock price

- [ ] **Step 5: Check logs for errors**

In Railway dashboard:
- Go to "Logs" tab
- Scroll through for any ERROR or CRITICAL messages
- If errors found, record them and troubleshoot

- [ ] **Step 6: Update documentation with live URL**

Edit: `README.md` Quick Start section

```markdown
## Quick Start

### Live Dashboard

Visit the deployed app: **[your-railway-domain](https://your-railway-domain)**

### Local Development
```

- [ ] **Step 7: Commit documentation update**

```bash
git add README.md
git commit -m "docs: add live deployment URL"
git push origin main
```

---

## Phase 4: Post-Deployment

### Task 8: Set Up Monitoring & CI/CD (Optional but Recommended)

**Files:**
- Create: `.github/workflows/test.yml`
- Create: `.github/workflows/deploy.yml`

- [ ] **Step 1: Create test workflow**

Create: `.github/workflows/test.yml`

```yaml
name: Tests

on: [push, pull_request]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      - uses: actions/setup-python@v4
        with:
          python-version: '3.11'
      - run: pip install -e '.[dev]'
      - run: ruff check src/ tests/
      - run: pytest tests/ -v
```

- [ ] **Step 2: Commit workflow**

```bash
git add .github/workflows/test.yml
git commit -m "ci: add GitHub Actions test workflow"
git push origin main
```

Railway will auto-redeploy on push, so CI/CD runs automatically.

- [ ] **Step 3: Set up error monitoring (optional)**

For production, consider:
- **Sentry** for error tracking: Add `sentry_sdk` to dependencies, configure in `main.py`
- **Datadog** for monitoring
- **Grafana** for dashboards

For now, monitor via Railway's built-in logs.

---

## Summary Checklist

**Before GitHub Push:**
- [ ] All tests pass locally
- [ ] Linting clean (ruff, mypy)
- [ ] No hardcoded secrets
- [ ] `.env` in `.gitignore`
- [ ] `.local/`, caches removed
- [ ] Documentation complete

**After GitHub Push:**
- [ ] Repository visible at github.com/simonwang5529E/mypeice
- [ ] All branches pushed
- [ ] CI/CD workflows added (optional)

**After Railway Deploy:**
- [ ] Dashboard loads at live URL
- [ ] API documentation accessible (`/docs`)
- [ ] Data chat endpoint works
- [ ] Investment endpoints work
- [ ] No critical errors in logs

**Final Step:**
- [ ] Share live URL with users
- [ ] Monitor first week for issues
