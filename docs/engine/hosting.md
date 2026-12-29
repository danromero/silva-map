# Hosting your map

The hosted map is a private website for your property, on your own Cloudflare account. The people you invite sign in with
their email address. It shows the map, saves routes, pins, photos, notes and tasks, and is what the [iPhone app](iphone.md)
connects to. You don't need it for the PDF, the HTML file or the GeoPackage.

These steps come from setting up one deployment. Everything up to signing in to Cloudflare has been repeated from a fresh clone; the part on a
new Cloudflare account hasn't. If a step is wrong, please open an issue.

## How it works

There is no Silva service. Your map, photos and notes are on your Cloudflare account, and nobody else runs or sees it. Four Cloudflare
products do the work:

| Product | What it does here |
| --- | --- |
| Zero Trust, the part called Access | The locked door. It asks for sign-in before a request reaches your map |
| Workers | Runs the website and serves the map files |
| D1 | The database: routes, pins, notes, tasks, and who is invited |
| R2 | Stores photos and recorded tracks |

**Signing in.** Someone opens your map's address and Cloudflare asks for their email. If the address is on your list, Cloudflare emails a
one-time code, so there are no passwords to make or lose. Cloudflare then attaches a signed pass to each request. The Worker checks that
pass and its own list of people, so if the door is ever removed by mistake, the map still refuses everyone.

**The iPhone app** can't type a code each time it syncs, so signing in once gives it that person's own key, called a service token. You
can take back one person's key without touching anyone else's.

**What's public:** only `check_host`, which answers yes or no to whether an email is invited, and `home_host`, if you use one.

## What it costs

For a family, usually only the domain. These are Cloudflare's free allowances as of December 2026; check the links, since they change.

| | Free allowance |
| --- | --- |
| [Zero Trust](https://www.cloudflare.com/plans/sase-zero-trust/) | 50 people. Phones' service tokens don't count. Setup asks for payment details even on the free plan |
| [Workers](https://developers.cloudflare.com/workers/platform/pricing/) | 100,000 requests a day. Every map file counts as one, and opening the map loads about two dozen. The paid plan starts at $5 a month |
| [D1](https://developers.cloudflare.com/d1/platform/pricing/) | 5 GB, 5 million rows read and 100,000 written a day |
| [R2](https://developers.cloudflare.com/r2/pricing/) | 10 GB, then $0.015 per GB a month |

## What you need

- A Cloudflare account, and a domain whose DNS is on that same account and shows as active there.
- [Zero Trust](https://developers.cloudflare.com/cloudflare-one/) and [R2](https://developers.cloudflare.com/r2/) turned on. Cloudflare may ask for a payment card for each.
- Node 22.18 or newer, and a built map from [getting started](getting-started.md).

## Where your property goes

The deploy and the iPhone build read a property at the root of the repository, not in a folder elsewhere. So work in a **private** copy
of this repository, with your property committed to it:

1. Create an empty private repository on your Git host.
2. Clone this one, and point it at yours:

   ```sh
   git clone https://github.com/danromero/silva-map.git my-map
   cd my-map
   git remote rename origin engine
   git remote add origin <your private repository's address>
   git push -u origin main
   ```

   **Don't use GitHub's Fork button:** a fork of a public repository is public.
3. Set up Python as in [getting started](getting-started.md#1-install), then start your property here, with `.` as the folder:

   ```sh
   .venv/bin/python scripts/build_property.py init . --name "My Woods" --boundary ~/Downloads/boundary.kml
   ```

4. Add these lines to the end of `property.toml`. The website and the app look for the map in these folders:

   ```toml
   [paths]
   package = "ios/HomeMap"
   pdf_dir = "output/pdf"
   ```

5. Create `data/zones-seed.json` with this line, which means no maintenance zones:

   ```json
   {"zones": [], "lines": []}
   ```

6. Run `fetch` and `build`, without `--property`. Then commit and push everything.

To get later engine changes, run `git pull --no-rebase engine main`.

## See it on your computer first

```sh
npm ci --prefix cloud
node scripts/serve_hosted_map.cjs --property .
```

Open http://localhost:8766. This needs no Cloudflare account, and nothing you save there is kept.

For a property in a folder of its own, such as the [demo](../../examples/demo-property/README.md), there's also a local map that saves:

```sh
node scripts/run_local_map.cjs --property ~/maps/my-woods
```

It runs the real server with a database on your disk, so routes, tasks, pins, zones and trail edits all work. It listens only on
your computer, and there's no sign-in: Sign Out asks who to be instead. So it can't take the place of hosting for a phone or
another person.

To let anyone try a made-up property without signing in, make [a public demo](../../examples/demo-property/README.md#put-it-online).
It's only for made-up places: everything in it is public.

## Set up Cloudflare

Commands run from the repository's root. `cf` is Cloudflare's command line tool, installed by `npm ci`:

```sh
export PATH="$PWD/cloud/node_modules/.bin:$PATH"
cf auth login
cf accounts list
```

If the list has more than one account, also run `export CLOUDFLARE_ACCOUNT_ID=<the one to use>`. In a new terminal, run every `export` again.

1. **Create the database and the file store.** Keep the `uuid` the first command prints: it's the database's id.

   ```sh
   cf d1 create --name my-woods
   cf r2 buckets create --name my-woods-files
   ```

2. **Protect the map's address before anything is there.** In the Cloudflare dashboard, open Zero Trust, then:
   - **Team name:** choose one, if you haven't. Yours is the part before `.cloudflareaccess.com`.
   - **Emailed codes:** under Integrations, Identity providers, add **One-time PIN**. A new account doesn't start with it, and without it the
     people you invite would each need a Cloudflare account.
   - **A service token:** under Access controls, Service credentials, create one named `setup`. You won't need its secret.
   - **Two policies:** under Access controls, Policies, create these with exactly these names, because the scripts look for them.
     **Approved people** has the action Allow and includes your own email address. **Approved devices** has the action Service Auth and
     includes the service token `setup`, since a policy needs one rule to be saved.
   - **The application:** under Access controls, Applications, create a self-hosted one for the public hostname `map.example.com` (your
     own domain). Add both policies, and allow One-time PIN as a way to sign in. Then edit the application and copy its **Application
     Audience (AUD) tag**, under Additional settings.

   Cloudflare renames these menus now and then. The settings matter, not where they are.

3. **Fill in `[deploy]`** in `property.toml`. `init` wrote these lines commented out, so remove each `# ` and add `d1_id`:

   ```toml
   [deploy]
   worker = "my-woods"
   d1_name = "my-woods"
   d1_id = "<the database's id>"
   r2_bucket = "my-woods-files"
   account_id = "<your account id>"
   home_host = ""
   map_host = "map.example.com"
   check_host = "check.example.com"
   access_team = "<your team name>"
   access_aud = "<the AUD tag>"
   editors = ["you@example.com"]
   ```

   `check_host` is a small public address that tells the iPhone app whether an email is invited. Leave it empty if you won't use the
   app. `home_host` is an optional public front page. Both must be on your domain, without an Access application. Every other key is in
   [settings](property-config.md#deploy).

4. **Create the tables.** The first command writes your settings where `cf` reads them; without it the second one stops:

   ```sh
   .venv/bin/python scripts/deploy_config.py
   (cd cloud && cf d1 migrations apply <the database's id>)
   ```

## Deploy

Commit and push your changes first, because only what's on your `origin/main` is deployed.

```sh
.venv/bin/python scripts/cloud_deploy.py
```

It runs the tests, builds, deploys, and checks that the map asks for a sign-in. It uses `CLOUDFLARE_API_TOKEN` if that's set, else a
token in the Mac's Keychain, else your `cf` sign-in.

**The first time, a new address can take a few minutes to work,** and the command may end with `FAILED` checks. Wait, then run it again.
If a check still fails, look at step 2 before you invite anyone.

**Open the map in a private browser window.** You must see Cloudflare's sign-in page. The map refuses you after you sign in until you add
yourself, below. If you see your map without signing in, delete the
Worker in the dashboard at once and check step 2.

## Add people

The first person is you:

```sh
.venv/bin/python scripts/cloud_add_person.py you@example.com "My iPhone"
.venv/bin/python scripts/cloud_add_person.py --role you@example.com assigner "Your name"
```

The first command lets the address in and makes a token for that person's phone. The second lets you create and assign tasks. Run the
first for each person you invite; without a role they're guests, who see the map and their own things.

- **Who can edit** the map, trails and zones is the `editors` list in `property.toml`. A change there needs a deploy.
- **To remove someone,** take their address out of the Approved people policy, delete their service token in Zero Trust, and
  delete their row from `allowed_emails` in the database.
- Phone tokens last a year. Run the first command again before then.

## Update the map

Build, commit, push and deploy again. Leave `github_repo` empty: publishing edits made on the website back into Git needs a
workflow that isn't part of this repository yet.

## Undo a deploy

```sh
cd cloud
cf workers deployments list --worker my-woods
cf workers deployments create --worker my-woods --strategy percentage --versions '[{"version_id":"<an earlier id>","percentage":100}]'
```

This brings back the earlier site. It doesn't change the database or photos.
