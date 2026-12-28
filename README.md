# Enono server

The Django and PostgreSQL side of Enono. The React side is in
[enono_web](https://github.com/the-future-people/enono_web).

- `develop` is where we build and test.
- `main` holds the stable version once the project is live.

## Run it locally

Keep the two repositories side by side:

```
some-folder/
  enono/
  enono_web/
```

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) running. From `enono`:

```powershell
docker compose up -d --wait     # start PostgreSQL, Django and React
docker compose down             # stop them and keep the data
docker compose logs -f server   # watch what a part is doing: db, server or web
```

The frontend is at <http://localhost:5173> and the server at <http://localhost:8010>.

Edits to the code show up by themselves. After a change to `requirements.txt`, `package-lock.json`
or the migrations, run `docker compose restart`, which installs and migrates.

Run Django commands inside the server's container:

```powershell
docker compose exec server python manage.py createsuperuser   # then sign in at http://localhost:8010/admin/
docker compose exec server python manage.py makemigrations
docker compose exec server python manage.py test
```

If another program uses one of those ports, set `SERVER_PORT` or `WEB_PORT` in `.env`.
`docker compose down --volumes` also **deletes the local database**.

`compose.yaml` is for local work only. Other settings are listed in `.env.example`.

## Where things are

- `business/`: the eatery, its branches and tax rates
- `people/`: staff, roles, sign-in and manager PINs
- `menu/`: categories, items and their options
- `sales/`: orders, payments, cancellations and shifts. The rules are in `sales/services.py`.

The owner changes the menu, staff, branches and tax at `/admin/`. `manage.py seed_demo` adds the
sample menu and staff from the mockup, on a local computer only.

## Putting it online

The `Dockerfile` is what Railway builds. Each start updates the database first. It needs:

| Variable | Value |
| --- | --- |
| `SECRET_KEY` | A long random text |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `WEB_ORIGINS` | The frontend's address, such as `https://enono.vercel.app` |
| `OWNER_USERNAME`, `OWNER_PASSWORD` | The first owner sign-in, 10 characters or more. Remove them after the first start. |

Set the health check path to `/api/health`.
