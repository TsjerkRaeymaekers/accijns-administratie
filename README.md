# Accijns Administratie (Belgium)

Brewery inventory and excise duty administration system for **Belgium** — fully compliant with Belgian excise regulations.

## Belgian Excise Compliance Features

This app implements the three documents required by FOD Financiën for each tax warehouse:

| Document | Dutch Term | Feature |
|----------|------------|---------|
| Raw materials stock card | Voorraadfiche grondstoffen | `/reports/stock-cards` + Beer Types (basislijst) |
| Work register | Werkregister | `/work-register` |
| Finished products stock card | Voorraadfiche afgewerkte producten | `/reports/stock-cards` + Finished Goods |

### Additional Compliance Features

- **Equipment traceability**: Track fermenters and equipment used per batch
- **Fermenter WIP tracking**: Log beer transfers between fermenters (fill, transfer, drain)
- **AC4 report**: Generate excise declaration report for PLDA submission
- **Loss registration**: Record inventory losses and damages
- **Inventory movements**: Full audit trail of all stock changes
- **3-year retention**: All records stored in SQLite database

## Features

- **Batch tracking** with AC4 number, degrees Plato, and beer type
- **Belgian excise calculation**: EUR 0.748/hl/degree Plato (or EUR 1.87/hl/degree alcohol)
- **Beer type base lists** (basislijst): Recipe per beer type with raw materials per hl
- **Equipment registry**: Fermenters, kettles, and other equipment with batch traceability
- **Raw material inventory**: Track ingredients with min-stock alerts
- **Finished goods inventory**: Bottles (33cl, 75cl) and barrels (20l, 30l) linked to batches
- **Work register**: Automatic logging of purchases and consumption
- **Invoice management**: Upload invoices for raw materials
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

## Reports

| Report | URL | Purpose |
|--------|-----|---------|
| Stock Cards | `/reports/stock-cards` | Printable voorraadfiches for raw materials and finished products |
| AC4 Report | `/reports/ac4` | Excise declaration summary for PLDA submission |
| Work Register | `/work-register` | Purchase and consumption log |

## Database

SQLite database (`brewery.db`) is created automatically on first run.
Uploaded invoices are stored in `uploads/`.
