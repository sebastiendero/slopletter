FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && test -f /usr/share/zoneinfo/Europe/Paris \
    && groupadd --gid 10001 slop \
    && useradd --uid 10001 --gid slop --no-create-home --shell /usr/sbin/nologin slop \
    && install -d -o slop -g slop /app/data /app/reports

COPY *.py schema.sql ./
COPY templates/ templates/
COPY static/ static/
USER slop
EXPOSE 8765
CMD ["python", "website.py"]
