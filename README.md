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
- **AI invoice extraction**: Automatically extract line items from invoices using Mistral AI
- **Dashboard**: Overview with Belgian excise calculator

## AI Invoice Extraction

To enable AI extraction of invoice line items:

1. Get a Mistral AI API key from https://console.mistral.ai
2. Set the environment variable:
   ```bash
   export MISTRAL_API_KEY="your-api-key"
   ```
3. Upload an invoice, then click **🤖 Extract with AI** on the Invoices page

The AI will:
- Read the invoice document (PDF, image)
- Extract line items (description, quantity, unit price)
- Match items to existing ingredients or create new ones
- Update stock and work register automatically

## Setup

```bash
pip install -r requirements.txt
python app.py
```

The app runs at http://localhost:5000

## Belgian Excise Rates

| Component | Rate |
|-----------|------|
| Accijns (shared with Luxembourg) | EUR 0.7933/hl°Plato |
| Bijzondere accijns (Belgian treasury) | EUR 1.2110/hl°Plato |
| **Standard total** | **EUR 2.0043/hl°Plato** |
| **Small brewery rate** (50% reduction, ≤200,000 hl/year) | **EUR 1.0022/hl°Plato** |

### Packaging Duty (verpakkingsheffing)

| Packaging | Rate | Applies? |
|-----------|------|----------|
| Bottles (33cl, 75cl) | EUR 9.86/hl | Yes (consumer packaging) |
| Barrels (20l, 30l) B2B | — | No (excise suspension) |
| Reusable packaging | EUR 1.41/hl | With approval only |

### Calculation Rules

1. Volume rounded **down** to nearest liter (0.01 hl)
2. Plato degrees rounded **up** to category (per 2°: 1-3→2, 3-5→4, etc.)
3. hl°Plato rounded **down** to whole numbers
4. Small breweries (≤200,000 hl/year) get 50% reduced rate

*Configure `ANNUAL_PRODUCTION_HL` and `SMALL_BREWERY_REDUCTION` in `app.py`.*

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
