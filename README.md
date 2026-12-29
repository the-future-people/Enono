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
- `people/`: staff, roles, devices, sign-in and manager PINs. The rules are in `people/auth.py`.
- `menu/`: categories, items, their options and extras
- `sales/`: days, orders, payments, cancellations, shifts and expenses. The rules are in
  `sales/services.py`, those for a day in `sales/days.py`, and those for closing a shift in
  `sales/drawers.py`.

The owner changes the menu, staff, branches and tax at `/admin/`. `manage.py seed_demo` adds the
sample menu and staff from the mockup, on a local computer only.

## Signing in

- **Devices**: a new till or kitchen screen works only after the owner signs in on it and approves
  it. Switch a lost one off under Devices at `/admin/`, and everyone on it is signed out.
- **Staff** tap their name, then enter a 4-number PIN. Five wrong tries lock the person.
- **Managers** also have a 6-number PIN. At the till it approves cancellations, unlocks a
  person and sets a new PIN. Each unlock and new PIN is listed under PIN changes at `/admin/`.
- **The owner** uses a username and password, and sets the managers' PINs at `/admin/`. To replace
  a lost password: `docker compose exec server python manage.py changepassword <username>`.

## The kitchen

- An order goes from New Orders to Preparing to Ready. A cook opens a new order to see it in full
  before starting it.
- Once the customer or waiter has the food, someone in the kitchen or at the till taps Collected.
  The order then moves to History, which shows what was collected today.
- The kitchen screen can put a step back for a few seconds after a wrong tap. Every move is kept
  with the order, with who made it.
- A cancelled order stays on the kitchen screen for up to 2 hours, until a cook taps OK.
- Each dish shows the picture chosen for it on the menu at `/admin/`, or a
  plain plate if none is.

## Orders at the till

- **Extras**, such as shito, are listed under Extras at `/admin/`, free or priced. Choose which
  ones go with a dish on the dish itself. A sale keeps its own copy of their names and prices.
- **Tables**: set how many a branch has on the branch. With 0, the till doesn't ask for one.
- **Mobile money** needs the transaction ID from the payment message, and an ID can't be used
  twice. A manager's PIN lets a sale through when the message is late or one payment covers two
  orders. Without a connection the sale goes through, and a repeated ID is marked for review once
  it arrives. To list the sales still waiting for an ID, use the filter on Orders at `/admin/`.
- The kitchen sees the table, the name and the extras, but never the phone number or the money.

## The day sheet

- Every shift, sale, refund, expense and comment belongs to a **day**. The day opens with the first
  shift. Weeks (Monday to Sunday), months and years are worked out from its date.
- A refund counts on the day the money goes back, not on the day of the sale.
- **Expenses** come out of a cashier's drawer or mobile money. A cashier needs a manager's PIN
  above the expense limit, which the owner sets under Business at `/admin/`. A mistake is crossed
  out and stops counting, but stays on the sheet.
- **Closing**: every shift is closed first, by its cashier or by a manager if they have left. Then
  a manager or the owner counts the day's cash, without the starting cash. A difference needs a
  reason.
- A closed day is locked. Today can be opened again with a reason. For an earlier day, a correction
  goes on today's sheet, and each day shows the other. A correction changes what is left from the
  day, but not the cash that should be in the drawers.
- If a day wasn't closed, managers and the owner see a bar until it is, and selling goes on under
  the new day. The owner also sees it from 11 PM on the same day.
- A sale that arrives after its day was closed counts on that day and is listed there. The saved
  count doesn't change.
- A cashier sees only their own expenses and comments, never the totals.

## Closing a shift

- A cashier closes alone: check what is unfinished, count the notes, count the coins, put the money
  away. Unfinished orders and missing mobile money IDs only warn.
- If the first count doesn't match, the till says only that and asks for a second one. Then it shows
  the difference and asks for a reason. Every count is kept.
- A sale or expense after the count means counting again.
- The starting cash stays in the drawer. The rest is marked "not received yet" until a manager
  confirms it on the Day tab, with another amount if that is what they got.
- From GH₵ 5 short or over, managers and the owner see a bar until one of them has looked at it.
  Nobody can do that for a drawer they counted themselves, except the owner.
- The rules are in `sales/drawers.py`.

## Putting it online

The `Dockerfile` is what Railway builds. Each start updates the database first. It needs:

| Variable | Value |
| --- | --- |
| `SECRET_KEY` | A long random text |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
| `WEB_ORIGINS` | The frontend's address, such as `https://enono.vercel.app` |
| `OWNER_USERNAME`, `OWNER_PASSWORD` | The first owner sign-in, 10 characters or more. Remove them after the first start. |

Set the health check path to `/api/health`.
