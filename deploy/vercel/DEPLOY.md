# Deploying the EVENTWEFT static snapshot to Vercel

The Vercel deployment is the Next.js frontend in snapshot mode (`EVENTWEFT_DATA_MODE=snapshot`). It reads the API
responses committed in `frontend/public/snapshot/` and makes no API calls, so no backend is deployed. `/` and
`/evidence` are prerendered at build time. `/network` and `/validation` render per request, because their state is in
the URL, and `next.config.mjs` traces the snapshot files into their server functions.

## Before importing

The snapshot must be committed and pushed. To rebuild it after a change to the data, the config or the API, run this
from `backend/` with its virtual environment, then commit `frontend/public/snapshot/`:

```
python ../scripts/export_static_snapshot.py
```

The script runs `python -m eventweft.runs.regenerate` first if the run artifacts are missing. It prints the size by
kind and writes nothing if the snapshot is over 30 MB (`--max-mb`). The current snapshot is 8,221 files plus the manifest, 15.78 MB.

## Steps

1. Sign in at https://vercel.com with your GitHub account.
2. Click **Add New…**, then **Project**.
3. Under **Import Git Repository**, find `sainithya-2001/eventweft` and click **Import**. If it is not listed, click
   **Adjust GitHub App Permissions** and give Vercel access to the repository.
4. On **Configure Project**:
   - **Project Name**: `eventweft` (or any name).
   - **Framework Preset**: **Next.js** (detected once the root directory is set).
   - **Root Directory**: click **Edit**, select `frontend`, click **Continue**.
   - **Build and Output Settings**: leave the defaults, or set them explicitly:
     - **Build Command**: `npm run build`
     - **Output Directory**: Next.js default
     - **Install Command**: `npm ci`
   - **Environment Variables**: add **Key** `EVENTWEFT_DATA_MODE`, **Value** `snapshot`, then click **Add**. Do not set
     `EVENTWEFT_API_URL`.
5. Click **Deploy**. In the build log the route table should show `○ /` and `○ /evidence` (static) and `ƒ /network`
   and `ƒ /validation` (rendered on demand).
6. Open the deployment URL and check:
   - The footer reads `static snapshot · config 954b296d…`.
   - **Simulation & Validation**, **Run records**: each run shows its stored result hash, the frozen record's hash,
     "matches the frozen record" and "Live re-run requires the API — see the README to run locally."
   - **Dependency Network**: an airport drill-down and a tail chain open.
7. Put the URL in the **Live demo** section of the repository README.

## Settings to know

- **Node.js version**: under **Settings > Build and Deployment > Node.js Version**, use `22.x`.
- **Updates**: every push to `main` redeploys. Pull requests get preview deployments with the same settings.
- **Without `EVENTWEFT_DATA_MODE=snapshot`** the build succeeds, but every page tries the API at
  `http://localhost:8000` and shows "API not reachable". Check the variable is set for **Production** (and
  **Preview**), then redeploy.
