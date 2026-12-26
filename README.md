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

Then, from `enono`:

```powershell
python dev.py
```

This starts the server at <http://localhost:8000> and the frontend at <http://localhost:5173>.
Press Ctrl+C to stop both.

The Python packages are in `.venv`, so use its Python for Django commands:

```powershell
.venv\Scripts\python manage.py createsuperuser   # then sign in at http://localhost:8000/admin/
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py test
```

Settings come from `.env`, which stays on your computer. `.env.example` lists them.
