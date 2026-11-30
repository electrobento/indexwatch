# Running a public demo

IndexWatch has a **demo mode** for showing the interface to people without installing anything. It is meant for a **separate public deployment**, never for your real IndexWatch.

## What demo mode does

Set `DEMO_MODE=1` and IndexWatch:

- builds its own **sample data** at start (invented indexers, titles and numbers; dates are always recent) and rebuilds it every 12 hours (`DEMO_RESET_HOURS`);
- needs **no login** and is **read-only**: every request except a plain page view is refused, so nothing can be saved, added, connected or deleted;
- closes the webhooks, setup guide, login and CSV export;
- never makes a connection to a Radarr or Sonarr (no clients, no background jobs, the connection test is off);
- adds a "Demo" banner to every page and sends strict browser security headers.

It **refuses to start** if the data folder holds a real IndexWatch database (it only ever clears a database it created itself), or if Radarr/Sonarr credentials are set in the environment. That protects a real installation if the flag is set on it by mistake. The tests that prove all of this are in `tests/test_demo.py`.

Try it on your own computer (nothing is exposed beyond `localhost:8089`):

```
docker compose -f docker-compose.demo.yml up --build
```

## Hosting it on Google Cloud Run

Cloud Run runs a container on demand and scales to zero when nobody is looking, so a demo that gets a few visitors costs little or nothing. At the time of writing its monthly free tier includes 2 million requests and a few hundred thousand vCPU/memory-seconds; check the [current pricing](https://cloud.google.com/run/pricing) for your region. You need a Google Cloud project with a **billing account** (a card), even if you stay inside the free tier.

1. Install the [gcloud CLI](https://cloud.google.com/sdk/docs/install), then `gcloud auth login` and pick or create a project: `gcloud config set project YOUR_PROJECT_ID`.
2. **Set a budget alert first** (Console, Billing, Budgets & alerts), for example a few dollars a month with email alerts. This is your safety net against surprise bills.
3. From a clone of this repository, deploy:

   ```
   gcloud run deploy indexwatch-demo \
     --source . \
     --region us-central1 \
     --allow-unauthenticated \
     --max-instances 2 \
     --memory 512Mi \
     --set-env-vars DEMO_MODE=1
   ```

   It builds the repository's `Dockerfile` with Cloud Build and stores the image in Artifact Registry (it may ask to enable those APIs: answer `y`). When it finishes it prints the service URL.
4. Open the URL. You should see the Indexers page with the Demo banner.

Notes:

- `--max-instances 2` caps how far it can scale, which also caps cost if the link is shared widely. Each instance builds the same sample data on its own.
- The first visit after a quiet period takes a second or two (the container starts and builds the sample data). That is normal for scale-to-zero. Setting `--min-instances 1` avoids it but is billed continuously.
- Cloud Run provides HTTPS. A custom domain is optional (Cloud Run domain mappings).
- To update the demo after a new release, run the same `gcloud run deploy` command again from the new code.
- To remove it: `gcloud run services delete indexwatch-demo --region us-central1`. Artifact Registry keeps the built images, so delete the `cloud-run-source-deploy` repository too if you want them gone.
- Cloud Run cannot pull directly from `ghcr.io`, which is why the command builds from source.

## Other hosts

Any host that runs a Docker image works: set `DEMO_MODE=1`, keep the data folder empty (a temporary or `tmpfs` folder is ideal) and expose port 8080. Put a cheap rate limit or CDN in front if you expect heavy traffic.
