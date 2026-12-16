# Running a public demo

The project's own demo runs on Render's free tier: <https://indexwatch-latest.onrender.com>.

IndexWatch has a **demo mode** for showing the interface to people without installing anything. It is meant for a **separate public deployment**, never for your real IndexWatch.

## What demo mode does

Set `DEMO_MODE=1` and IndexWatch:

- builds its own **sample data** at start (invented indexers, titles, prices and numbers, about 14 months of history; dates are always recent) and rebuilds it every 12 hours (`DEMO_RESET_HOURS`). Pricing is on, and the Grabs page has a few saved views;
- needs **no login** and is **read-only**: every request except a plain page view is refused, so nothing can be saved, added, connected or deleted;
- closes the webhooks, setup guide, login and CSV export;
- never makes a connection to a Radarr or Sonarr (no clients, no background jobs, the connection test is off);
- adds a "Demo" banner to every page and sends strict browser security headers.

It **refuses to start** if the data folder holds a real IndexWatch database (it only ever clears a database it created itself), or if Radarr/Sonarr credentials are set in the environment. That protects a real installation if the flag is set on it by mistake. The tests that prove all of this are in `tests/test_demo.py`.

Try it on your own computer (nothing is exposed beyond `localhost:8089`):

```
docker compose -f docker-compose.demo.yml up --build
```

## Hosting it on Render (free, no card)

Render's free web service runs a Docker image and **has no credit card requirement**. Without a payment method on file, Render suspends a free service for the rest of the month if it goes over its limits (750 instance hours, 5 GB of bandwidth) instead of billing you, so it cannot charge you. Check [Render's current free-tier terms](https://render.com/docs/free) when you sign up, because they change.

The trade-offs: the free instance is small, **goes to sleep after 15 idle minutes and takes about a minute to wake**, and Render may restart it at any time. That is fine for a demo, which keeps nothing and rebuilds its sample data on every start.

You need a release of IndexWatch that includes demo mode (0.2.0 or later), because the demo is the published image run with one setting.

1. Sign in at [render.com](https://render.com) (signing in with GitHub is easiest). **Do not add a payment method.**
2. New, **Web Service**, then deploy an **existing image from a registry** and enter `ghcr.io/electrobento/indexwatch:latest` (use your own GitHub name if you forked it). The image must be public.
3. Choose the **Free** instance type and pick the region closest to your visitors.
4. Add environment variables: `DEMO_MODE` = `1` and `PORT` = `8080` (IndexWatch listens on 8080).
5. In the service's settings set the **health check path** to `/health`.
6. Deploy. When it is live, Render shows a `https://....onrender.com` address. Open it: you should see the Indexers page with the Demo banner. The very first load after a quiet spell is slow.

To update the demo after a new release, use **Manual Deploy** on the service (or turn on auto-deploy). To remove it, delete the service.

## Hosting it on Google Cloud Run (optional)

Google Cloud Run also works, but it needs a billing account (a card) and **has no hard spending cap**: a budget alert only emails you. Use `--max-instances` to limit the worst case and set a budget alert before you deploy. It cannot pull from `ghcr.io`, so it builds from source.

```
gcloud run deploy indexwatch-demo --source . --region us-central1 --allow-unauthenticated \
  --max-instances 1 --memory 512Mi --set-env-vars DEMO_MODE=1
```

Run it from a clone of this repository (it builds the `Dockerfile` with Cloud Build and stores the image in Artifact Registry). Remove it with `gcloud run services delete indexwatch-demo --region us-central1`, and delete the `cloud-run-source-deploy` repository to remove the stored images. See [Cloud Run pricing](https://cloud.google.com/run/pricing).

## Other hosts

Any host that runs a Docker image works: set `DEMO_MODE=1`, keep the data folder empty (a temporary or `tmpfs` folder is ideal) and expose port 8080. Put a rate limit or CDN in front if you expect heavy traffic.
