FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 INVOICE_DB=/data/invoices.sqlite3
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tzdata texlive-latex-recommended texlive-fonts-recommended \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 invoice \
    && install -d -o invoice -g invoice /data
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./backend/
COPY ["templates/template_invoice.tex", "./templates/"]
COPY ["assets/logo.png", "./assets/"]
USER invoice
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
