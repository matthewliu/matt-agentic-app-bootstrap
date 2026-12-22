# Set up Umami analytics

Apps with a FastAPI backend and a web frontend include Umami page view tracking. Tracking is off by default. Give each app its own website in Umami. One Umami instance can track several apps.

Set up your app and verify sign-in first. If you already have access to an Umami instance, [connect your app](#connect-your-app). For a new instance, we recommend self-hosting on Render.

## Host Umami on Render

Umami is free, open-source software. When you host it yourself, you can use your own domain, change its settings, and choose when to update it. Keep the Umami project separate from the app's Blueprint. [Umami source](https://github.com/umami-software/umami) · [Umami settings](https://docs.umami.is/docs/environment-variables)

You can try this setup on Render's free plans. A free web service sleeps after 15 minutes without traffic. Free Render Postgres expires after 30 days. For ongoing analytics, budget for a web service that stays available and a database that keeps your data. Review both plans with the Render account owner before deployment. [Render free-tier limits](https://render.com/docs/free)

1. Sign in to [Render](https://dashboard.render.com/) and choose your workspace. Select **New > Project**. Give the project a name such as `Analytics`. Add both resources below to its Production environment. [Render projects guide](https://render.com/docs/projects)
2. Create a Postgres database for Umami. Choose a region and review the plan. Disable external access in the database's **Networking** settings. Copy its **Internal Database URL** from the database page. This URL contains credentials. [Render Postgres guide](https://render.com/docs/postgresql-creating-connecting)
3. Create a **Web Service**. Choose **Existing Image** and enter `docker.umami.is/umami-software/umami:latest`. Use the same region as the database. Review the compute plan. [Umami installation guide](https://docs.umami.is/docs/install) · [Render image deploy guide](https://render.com/docs/deploying-an-image)
4. In the Umami service's **Environment** settings, add the values below. Enter secrets in Render. Keep them out of Git and agent chat. [Umami environment variables](https://docs.umami.is/docs/environment-variables)

   | Setting | Value |
   | --- | --- |
   | `DATABASE_URL` | The internal URL of the Umami database. |
   | `APP_SECRET` | A unique secret. Generate it locally with `openssl rand -hex 32`. |
   | `PORT` | `3000` |

5. Deploy the service. Open its HTTPS URL. Sign in with Umami's initial administrator account and change its password immediately. Keep the new password in your password manager. [Umami login guide](https://docs.umami.is/docs/login)
6. Copy the service's HTTPS URL and [connect your app](#connect-your-app). Back up the Umami database before you update the image. [Umami update guide](https://docs.umami.is/docs/updates)

## Use Umami Cloud

Choose this option if you want Umami to manage the service, database, and updates. [Umami Cloud guide](https://docs.umami.is/docs/cloud)

1. [Sign up for Umami Cloud](https://docs.umami.is/docs/cloud/sign-up).
2. Verify your email in Umami. Choose where Umami stores your data.
3. Check the plan and limits for your account. Then [connect your app](#connect-your-app). The app uses `https://gateway.umami.is/api/send` by default.

## Connect your app

1. In Umami, open **Websites** and select **Add website**. Give the website a name. Enter your app's domain without `https://` or a path. Save the website. [Umami website guide](https://docs.umami.is/docs/add-a-website)
2. Edit the website and open **Tracking code**. Copy the value of `data-website-id`. The Bootstrap app has its own tracker. Adding Umami's script as well can count the same visit twice. [Umami tracking code guide](https://docs.umami.is/docs/collect-data)
3. Set `[app].umami_website_id` in `config/render.toml`. For a local test, use `config/app.toml`. If your app uses legacy environment settings, set `UMAMI_WEBSITE_ID` in the service environment or your local `.env`. Use a separate Umami website if you want to keep local visits out of production reports.
4. For a self-hosted instance, set `[app].umami_send_url` in the same TOML file. Use the HTTPS collector URL with `/api/send`, for example `https://analytics.example.com/api/send`. A legacy app uses `UMAMI_SEND_URL`. Umami Cloud uses the default URL. The website ID is public. The tracker needs no Umami API key. [Umami collection endpoint](https://docs.umami.is/docs/api/sending-stats)
5. Deploy the commit that contains the TOML settings. For a legacy app, use **Save and deploy** on Render. For a local app, restart the backend. [Render environment settings](https://render.com/docs/configure-environment-variables)

## Verify a page view

1. Open the app's sign-in page in a browser. In Umami, open the website's **Realtime** view and check for a visit.
2. If no visit appears, check the browser's **Network** panel. `GET /api/analytics/config` should return the expected website ID and send URL. If it returns `null`, check the app settings. The ID must be a UUID and the send URL must use HTTPS.
3. Check for a successful `POST` to the collector's `/api/send`. The browser can block it through a privacy setting or an extension. A self-hosted collector or proxy must accept requests from the app's origin. If the request succeeds, check that you selected the same website in Umami.

The browser sends the app hostname and a fixed page label. A Google app also sends successful sign-in, agent-key approval, and profile-change events from the API. These server events include an opaque account ID, the request ID, and the caller kind. They require `TELEMETRY_ID_SECRET` and an Umami website ID. The app leaves out email addresses and the changed values.

Set `[analytics].provider` to `off` to stop browser and server events in an app with shared analytics. Legacy environment-configured Google apps use `ANALYTICS_PROVIDER=off`. You can also clear the Umami website ID. Existing data stays in Umami.
