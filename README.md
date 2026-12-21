# Accijns Administratie

Brewery inventory and excise duty administration system.

## Features

- **Batch tracking**: Record production batches with volume and alcohol percentage
- **Inventory management**: Track ingredients (malt, hops, yeast) and stock levels
- **Excise duty calculation**: Automatic calculation of Dutch beer excise duties
- **Dashboard**: Overview of batches, inventory, and total excise owed

## Setup

```bash
pip install -r requirements.txt
python app.py
```

The app runs at http://localhost:5000

## Excise Duty Rate

Current rate: €17.53 per hl per degree of alcohol (Dutch beer excise tariff).

Formula: `excise = volume_hl × alcohol_percentage × 17.53`

## Database

SQLite database (`brewery.db`) is created automatically on first run.
