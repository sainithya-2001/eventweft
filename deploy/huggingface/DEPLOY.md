# Deploying EVENTWEFT to Hugging Face Spaces

> **Note:** Docker Spaces now require a paid Hugging Face plan; the primary deployment is the static Vercel snapshot (deploy/vercel).

The Space holds three files from this directory: `Dockerfile`, `start.sh` and `README.md`. `README.md` carries the
Spaces YAML header (`sdk: docker`, `app_port: 7860`). The Dockerfile clones the public repository at one commit, so
nothing else is uploaded. `DEPLOY.md` and `.gitattributes` stay in this repository.

## What the build does

1. Clones `https://github.com/sainithya-2001/eventweft` at `EVENTWEFT_REF` (default `main`).
2. Builds the frontend (`npm ci && npm run build`).
3. Installs the backend and runs `python -m eventweft.runs.regenerate`. This rebuilds `data/frozen/runs/` (10 runs)
   and `data/validation/` (6 records) from `data/frozen/baseline_2023.json`. The build fails unless every run's result
   SHA-256 equals the frozen record and every validation results file equals `results/validation_2023/manifest.json`.
   It never writes `data/config/` or `baseline_2023.json`. This step took about 6 minutes on a laptop; expect longer on
   the free CPU builder.
4. Starts the API on `127.0.0.1:8000` and the frontend on `0.0.0.0:7860` as user 1000 (`start.sh`). If either
   process exits, the container exits and Spaces restarts it.

## Steps

1. Sign in at https://huggingface.co.
2. Open https://huggingface.co/new-space.
3. Fill in the form:
   - **Owner**: your account. **Space name**: `eventweft` (or any name).
   - **Short description**: anything; `README.md` replaces it in step 7.
   - **License**: `mit`.
   - **Select the Space SDK**: **Docker**, then the **Blank** template.
   - **Space hardware**: **CPU basic** (free).
   - **Visibility**: Public or Private.
4. Click **Create Space**. The Space opens on its **App** tab with instructions for an empty Space.
5. Pin the commit (recommended). Open **Settings**, scroll to **Variables and secrets**, click **New variable**:
   - **Name**: `EVENTWEFT_REF`
   - **Value**: the full commit SHA to deploy, from `git rev-parse HEAD` in a checkout of the commit you want. That
     commit must contain `backend/eventweft/runs/regenerate.py`.
   - Click **Save**. Spaces passes Space variables to the Docker build as build args.

   Without this variable the build uses `main` as it is when the Space builds.
6. Open the **Files** tab. Click **+ Add file**, then **Upload files**.
7. Drag in `deploy/huggingface/Dockerfile`, `deploy/huggingface/start.sh` and `deploy/huggingface/README.md`. The
   uploaded `README.md` replaces the one the Space was created with.
8. Under **Commit changes to main**, enter a message such as `Deploy EVENTWEFT`, then click **Commit changes to main**.
9. The build starts on its own. Open the **App** tab and click **Logs** (or the **Building** status) to follow it. The
   regenerate step prints:

   ```
   note: normalized/manifest.json: matches the frozen record after line-end normalization
   data/frozen/runs/: regenerated, 10 runs, every result SHA-256 equal to baseline_2023.json
   data/validation/: regenerated, 6 records, every results file equal to results/validation_2023/manifest.json
   ```

   The note is expected: the frozen record hashed that file in a Windows (CRLF) checkout, and the build clones with
   LF line ends. The text is the same.
10. When the status turns **Running**, the **App** tab shows the Overview. To check the deployment, open
    **Simulation & Validation**, go to **Run records** and click **Re-run and verify** on a run. The result should
    read byte-identical.

## Updating

- To deploy another commit, change the `EVENTWEFT_REF` value under **Settings > Variables and secrets**, then use
  **Settings > Factory rebuild**.
- With `EVENTWEFT_REF` unset or `main`, a plain restart can reuse the cached clone. Use **Factory rebuild** to pick up
  new commits on `main`.

## If the build fails

- **`regenerate failed: ...`** names the file or run that differs. The checkout at `EVENTWEFT_REF` does not reproduce
  its frozen record. That can come from changed data or config, or from a newer library: the backend's dependencies are
  minimum versions, so a rebuild installs the latest. Fix it in the repository, not in the Space.
- **`git checkout` fails**: `EVENTWEFT_REF` is not a branch or commit of the public repository.
- **The app shows "API not reachable"**: open **Logs**. `start.sh` prints which process exited, and the container
  restarts.
