# Accijns Administratie (Belgium)

Brewery inventory and excise duty administration system for **Belgium**.

## Features

- **Batch tracking** with AC4 number and degrees Plato
- **Belgian excise calculation**: EUR 0.748/hl/degree Plato (or EUR 1.87/hl/degree alcohol)
- **Raw material inventory**: Track ingredients (malt, hops, yeast) with min-stock alerts
- **Finished goods inventory**: Bottles (33cl, 75cl) and barrels (20l, 30l) linked to batches and AC4 numbers
- **Invoice management**: Upload invoices (AI extraction coming soon)
- **Dashboard**: Overview with Belgian excise calculator

## Setup

```bash
pip install -r requirements.txt
python app.py
```

The app runs at http://localhost:5000

## Belgian Excise Rates

| Basis | Rate |
|-------|------|
| Per hl per degree Plato | EUR 0.748 |
| Per hl per degree alcohol | EUR 1.87 |

*Verify current rates with FOD Financien. Reduced rates may apply for small breweries.*

## Packaging Types

| Type | Volume |
|------|--------|
| Bottle 33cl | 0.33 L |
| Bottle 75cl | 0.75 L |
| Barrel 20l | 20 L |
| Barrel 30l | 30 L |

## Database

SQLite database (`brewery.db`) is created automatically on first run.
Uploaded invoices are stored in `uploads/`.
