# Run DoseProof where other people can open it

DoseProof is one Python process with a simulated plant, a loopback collector, a read-only evidence API, and an operator desk. It stores evidence in a local SQLite file. It is not a static site, not a Streamlit app, and not eight public servers.

The public process listens on `0.0.0.0` and the platform port (`PORT`, default `10000`). The collector, Modbus observer, and private controller stay on `127.0.0.1`. The evidence API still refuses POST, PUT, PATCH, and DELETE. FUXA stays a local read-only view and is not part of this hosted process.

## Which free host

No $0 host found in December 2026 keeps this kind of app awake 24 hours a day without a credit card or a paid plan.

| Host | Fit | Why it is not the one to use first |
| --- | --- | --- |
| GitHub Pages, Vercel, Netlify | Static or short functions | The plant, collector, and SQLite file need a long-running process. |
| Streamlit Community Cloud | Streamlit apps | This repository is Flask. |
| Hugging Face Spaces | Docker can run the process | A Docker or Gradio Space on free CPU now requires a paid Hugging Face plan. Static Spaces are free and cannot run this app. Free CPU Spaces that do run also sleep after about 48 hours idle. |
| Fly.io | Containers | New accounts get a small trial credit, not a standing free virtual machine. Ongoing use asks for a card. |
| PythonAnywhere free | A web app that is not spun down every 15 minutes | Always-on background tasks are paid. The free web app expires after a month unused, outbound internet is limited, and setup is manual. |
| Render free web service | Docker on one `*.onrender.com` URL | Sleeps after 15 minutes without a visit. The next visit waits about a minute. No credit card for the free instance. 750 free instance hours per workspace per month. |

**Use Render.** It is the smallest set of clicks for this repository, it does not need a card, and the sleep is the usual limit of every no-card option that can actually run the simulation. The SQLite file is deleted when the free instance sleeps or redeploys. That matches a classroom demo. It is not durable evidence storage.

## Run it on your own computer first

From the repository root, with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
$env:MVP_PUBLIC_DEMO = '1'
$env:PORT = '10000'
.\.venv\Scripts\python.exe -m monitor.public_app
```

On Linux or macOS:

```bash
python -m pip install -r requirements.lock.txt
MVP_PUBLIC_DEMO=1 PORT=10000 python -m monitor.public_app
```

Open `http://127.0.0.1:10000/` for evidence and `http://127.0.0.1:10000/operator/` for the desk.

Shared demo sign-ins, shown again on the desk, are public classroom identities:

| Name | Password | Role |
| --- | --- | --- |
| emmanuel | demo-requester | requester |
| thabani | demo-approver | approver |
| tranos | demo-operator | operator |

Leave `MVP_PUBLIC_DEMO` unset on a private laptop. People then set their own passwords with `python -m plant.desk_users set <name>`, and those hashes stay in the ignored `.env.desk-users.json` file.

`MVP_BEHIND_HTTPS=1` marks the desk cookie Secure. Set it on Render. Leave it unset for plain `http://127.0.0.1`.

## Put it on Render

These steps need Thabani's GitHub login. This repository cannot create the Render account.

1. Open [https://dashboard.render.com/register](https://dashboard.render.com/register) and choose **Sign up with GitHub**. Skip any plan that asks for a card. Stay on the free workspace.
2. Click **New +**, then **Blueprint**.
3. Select the GitHub account **thamas97** and the repository **doseproof-mvp**. If Render asks to install its GitHub app, allow it for this repository only.
4. Choose the branch you want to publish. Use `main` after this work is merged. Until then, select the branch that contains `render.yaml`.
5. Render reads `render.yaml`. The service name is `doseproof-mvp`, the plan is **Free**, and the health check is `/api/health`. Leave the env vars as written: `MVP_PUBLIC_DEMO=1`, `MVP_BEHIND_HTTPS=1`, `MVP_DATABASE=/tmp/doseproof.db`.
6. Click **Apply**. The first Docker build takes several minutes. When the service is **Live**, open the `https://….onrender.com` URL.
7. Confirm the evidence page loads, then open **Operator desk**. Sign in as `emmanuel` / `demo-requester`, submit 20 mg/s, sign in as `thabani` / `demo-approver` and approve, then sign in as `tranos` / `demo-operator` and execute. Return to the evidence page and refresh. The approved-change check should move from PENDING toward PASS as steps arrive. Human acceptance of the scenario register is still a separate review.

Render deploys again on every push to the connected branch. That is the auto-deploy. The GitHub Actions file `.github/workflows/deploy-render.yml` is optional. Add it only if you want Actions to call a deploy hook:

1. In the Render service, open **Settings** and copy the **Deploy Hook** URL.
2. In GitHub, open the repository **Settings → Secrets and variables → Actions → New repository secret**.
3. Name it `RENDER_DEPLOY_HOOK_URL` and paste the hook. Do not commit the hook. If this secret is absent, the workflow exits successfully and changes nothing.

Use either Render's GitHub connection or the hook, not both, or one push will build twice.

## Limits to say out loud

- The free service sleeps after 15 minutes of no visits. The next person waits about a minute. It is not a 24/7 hot server.
- 750 free hours per month covers one service that is awake all month. Sleeping time does not use those hours. If the hours run out, Render suspends the service until the next month.
- The database and the plant run disappear on sleep and on every deploy. Capture evidence you need before that, on a laptop, with the local evidence folder.
- The demo passwords are shared on purpose. They are not private accounts.
- The hosted desk can change the simulated feed. It still has no route to real equipment.
- FUXA and the Modbus observer are not published on the Render URL. Use them on the laptop as the runbook describes.

## Local three-service start

The laptop workflow is unchanged: collector, plant, and evidence API in separate windows, as `scripts/README.md` and `docs/integrated-evidence-path.md` describe. `python -m monitor.public_app` is the single process for a shared demo. It does not replace those windows for the original lab.
