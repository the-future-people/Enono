FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN SECRET_KEY=build-only DATABASE_URL=sqlite:///unused.sqlite3 python manage.py collectstatic --noinput

RUN useradd --no-create-home enono
USER enono

CMD ["sh", "start.sh"]
