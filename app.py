#!/usr/bin/env python3
"""Brewery inventory and excise duty administration - Belgium (compliant)."""

import sqlite3
import os
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify

try:
    from mistralai.client import Mistral
    MISTRAL_AVAILABLE = True
except ImportError:
    MISTRAL_AVAILABLE = False

app = Flask(__name__)
app.secret_key = 'brewery-secret-key-change-in-production'
DATABASE = 'brewery.db'
UPLOAD_FOLDER = 'uploads'
LOGO_FOLDER = 'static/logo'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(LOGO_FOLDER, exist_ok=True)

# Belgian excise rates for beer (per official FOD Financiën brochure)
# Standard rates: accijns + bijzondere accijns
EXCISE_RATE_ACCINS = 0.7933  # EUR per hl per degree Plato (shared with Luxembourg)
EXCISE_RATE_BIJZONDER = 1.2110  # EUR per hl per degree Plato (Belgian treasury)
EXCISE_RATE_TOTAL = EXCISE_RATE_ACCINS + EXCISE_RATE_BIJZONDER  # €2.0043/hl°Plato

# Packaging duty (verpakkingsheffing)
PACKAGING_DUTY_NON_REUSABLE = 9.86  # EUR per hl
PACKAGING_DUTY_REUSABLE = 1.41  # EUR per hl (requires approval)

# Small independent brewery reduction (max 50% below standard rate per EU Directive 92/83/EEC)
# Configure: set to 0.5 for 50% reduction, 0 for no reduction
SMALL_BREWERY_REDUCTION = 0.5  # 50% reduction for breweries ≤ 200,000 hl/year
SMALL_BREWERY_MAX_HL = 200000  # EU threshold for small breweries

# User's annual production (hl) - set this to your actual production
ANNUAL_PRODUCTION_HL = 12500  # User's brewery: < 12,500 hl/year


def get_plato_category(plato_degrees):
    """Round Plato degrees to nearest category (per 2 degrees, rounded up).
    Belgium bills per category: 1-3→2, 3-5→4, 5-7→6, etc.
    """
    if not plato_degrees:
        return 0
    # Round up to nearest even number (category)
    import math
    return int(math.ceil(plato_degrees / 2.0) * 2)


def round_volume_hl(volume_hl):
    """Round volume down to nearest liter (fractions of a liter ignored).
    1 hl = 100 liters. So round down to nearest 0.01 hl.
    """
    import math
    return math.floor(volume_hl * 100) / 100


def round_hl_plato(hl_plato):
    """Round hl°Plato down to whole numbers (fractions ignored)."""
    import math
    return math.floor(hl_plato)


def get_applicable_rate():
    """Get the applicable excise rate based on annual production.
    Small breweries (≤200,000 hl/year) get reduced rate (max 50% reduction).
    """
    if ANNUAL_PRODUCTION_HL <= SMALL_BREWERY_MAX_HL:
        return EXCISE_RATE_TOTAL * (1 - SMALL_BREWERY_REDUCTION)
    return EXCISE_RATE_TOTAL


PACKAGING_TYPES = {
    'bottle_33cl': {'name': 'Bottle 33cl', 'volume_l': 0.33, 'reusable': False, 'packaging_duty': True},
    'bottle_75cl': {'name': 'Bottle 75cl', 'volume_l': 0.75, 'reusable': False, 'packaging_duty': True},
    'barrel_20l': {'name': 'Barrel 20l', 'volume_l': 20, 'reusable': True, 'packaging_duty': False},
    'barrel_30l': {'name': 'Barrel 30l', 'volume_l': 30, 'reusable': True, 'packaging_duty': False},
}


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def safe_float(value, default=None):
    """Safely convert a value to float, returning default if empty/invalid."""
    if value is None or value == '':
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def init_db():
    conn = get_db()
    c = conn.cursor()
    
    # Create tables first (if not exists)
    c.execute('''
        CREATE TABLE IF NOT EXISTS ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0,
            min_stock REAL DEFAULT 10,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_number TEXT UNIQUE NOT NULL,
            beer_name TEXT NOT NULL,
            beer_type_id INTEGER,
            ac4_number TEXT,
            volume_hl REAL NOT NULL,
            alcohol_percentage REAL,
            plato_degrees REAL,
            production_date DATE NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Migration: add missing columns to existing batches table
    try:
        c.execute("SELECT beer_type_id FROM batches LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE batches ADD COLUMN beer_type_id INTEGER")
    
    try:
        c.execute("SELECT ac4_number FROM batches LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE batches ADD COLUMN ac4_number TEXT")
    
    try:
        c.execute("SELECT plato_degrees FROM batches LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE batches ADD COLUMN plato_degrees REAL")
    
    # Equipment / fermenters
    c.execute('''
        CREATE TABLE IF NOT EXISTS equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            equipment_type TEXT NOT NULL,
            capacity_l REAL,
            serial_number TEXT,
            purchase_date DATE,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Raw materials / ingredients
    c.execute('''
        CREATE TABLE IF NOT EXISTS ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0,
            min_stock REAL DEFAULT 10,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Beer type base list (basislijst) - recipe per beer type
    c.execute('''
        CREATE TABLE IF NOT EXISTS beer_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            plato_degrees REAL NOT NULL,
            brewing_yield REAL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Base list ingredients (raw materials per hl for each beer type)
    c.execute('''
        CREATE TABLE IF NOT EXISTS beer_type_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            beer_type_id INTEGER NOT NULL,
            ingredient_id INTEGER NOT NULL,
            quantity_per_hl REAL NOT NULL,
            FOREIGN KEY (beer_type_id) REFERENCES beer_types(id),
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
        )
    ''')
    
    # Batch equipment usage (fermenters used)
    c.execute('''
        CREATE TABLE IF NOT EXISTS batch_equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            equipment_id INTEGER NOT NULL,
            start_date DATE,
            end_date DATE,
            notes TEXT,
            FOREIGN KEY (batch_id) REFERENCES batches(id),
            FOREIGN KEY (equipment_id) REFERENCES equipment(id)
        )
    ''')
    
    # Fermenter transfers (WIP - work in progress beer movements)
    c.execute('''
        CREATE TABLE IF NOT EXISTS fermenter_transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            from_equipment_id INTEGER,
            to_equipment_id INTEGER NOT NULL,
            transfer_type TEXT NOT NULL,
            volume_l REAL NOT NULL,
            transfer_date DATE NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (batch_id) REFERENCES batches(id),
            FOREIGN KEY (from_equipment_id) REFERENCES equipment(id),
            FOREIGN KEY (to_equipment_id) REFERENCES equipment(id)
        )
    ''')
    
    # Batch ingredients (actual usage per batch)
    c.execute('''
        CREATE TABLE IF NOT EXISTS batch_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            ingredient_id INTEGER NOT NULL,
            quantity_used REAL NOT NULL,
            FOREIGN KEY (batch_id) REFERENCES batches(id),
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
        )
    ''')
    
    # Finished goods inventory
    c.execute('''
        CREATE TABLE IF NOT EXISTS finished_goods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            packaging_type TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            ac4_number TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        )
    ''')
    
    # Inventory movements (all stock changes)
    c.execute('''
        CREATE TABLE IF NOT EXISTS inventory_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ingredient_id INTEGER,
            finished_good_id INTEGER,
            movement_type TEXT NOT NULL,
            quantity REAL NOT NULL,
            reference TEXT,
            invoice_number TEXT,
            batch_id INTEGER,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id),
            FOREIGN KEY (finished_good_id) REFERENCES finished_goods(id),
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        )
    ''')
    
    # Loss / damage registration
    c.execute('''
        CREATE TABLE IF NOT EXISTS inventory_losses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ingredient_id INTEGER,
            finished_good_id INTEGER,
            quantity REAL NOT NULL,
            reason TEXT NOT NULL,
            reported_by TEXT,
            loss_date DATE NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id),
            FOREIGN KEY (finished_good_id) REFERENCES finished_goods(id)
        )
    ''')
    
    # Work register (purchases and consumption of raw materials)
    c.execute('''
        CREATE TABLE IF NOT EXISTS work_register (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_type TEXT NOT NULL,
            ingredient_id INTEGER NOT NULL,
            quantity REAL NOT NULL,
            reference TEXT,
            invoice_number TEXT,
            batch_id INTEGER,
            entry_date DATE NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id),
            FOREIGN KEY (batch_id) REFERENCES batches(id)
        )
    ''')
    
    # Invoices
    c.execute('''
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_number TEXT UNIQUE NOT NULL,
            supplier TEXT,
            invoice_date DATE,
            file_path TEXT,
            total_amount REAL,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            description TEXT NOT NULL,
            quantity REAL,
            unit_price REAL,
            total_price REAL,
            ingredient_id INTEGER,
            FOREIGN KEY (invoice_id) REFERENCES invoices(id),
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
        )
    ''')
    
    # App settings (key-value store)
    c.execute('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Default settings
    default_settings = {
        'app_name': 'Brewery Admin (BE)',
        'theme': 'light',
        'language': 'en',
        'logo_path': '',
        'smtp_host': '',
        'smtp_port': '587',
        'smtp_user': '',
        'smtp_password': '',
        'smtp_from': '',
        'invoice_recipient': '',
        'mistral_api_key': '',
        'company_name': '',
        'company_vat': '',
        'company_address': '',
    }
    for key, value in default_settings.items():
        c.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (key, value))
    
    conn.commit()
    conn.close()


def calculate_belgian_excise(volume_hl, plato_degrees=None, alcohol_percentage=None):
    """Calculate Belgian excise duty in EUR with correct rounding and rates.
    Follows FOD Financiën rules:
    - Volume rounded down to nearest liter
    - Plato rounded to category (per 2 degrees, rounded up)
    - hl°Plato rounded down to whole numbers
    - Small breweries get reduced rate
    """
    if not plato_degrees and alcohol_percentage:
        plato_degrees = convert_alcohol_to_plato(alcohol_percentage)
    if not plato_degrees:
        return 0, 0, 0
    
    # Step 1: Round volume down to nearest liter (0.01 hl)
    volume_hl_rounded = round_volume_hl(volume_hl)
    
    # Step 2: Get Plato category (round up to nearest even number)
    plato_category = get_plato_category(plato_degrees)
    
    # Step 3: Calculate hl°Plato and round down to whole numbers
    hl_plato = volume_hl_rounded * plato_category
    hl_plato_rounded = round_hl_plato(hl_plato)
    
    # Step 4: Apply applicable rate (standard or reduced for small breweries)
    rate = get_applicable_rate()
    excise = hl_plato_rounded * rate
    
    return round(excise, 2), volume_hl_rounded, plato_category


def calculate_packaging_duty(volume_hl, packaging_type='bottle_33cl'):
    """Calculate packaging duty (verpakkingsheffing).
    Only applies to consumer packaging (bottles), not B2B barrels.
    Non-reusable bottles: €9.86/hl, Reusable: €1.41/hl
    """
    pkg = PACKAGING_TYPES.get(packaging_type, {})
    if not pkg.get('packaging_duty', False):
        return 0.0
    volume_hl_rounded = round_volume_hl(volume_hl)
    rate = PACKAGING_DUTY_REUSABLE if pkg.get('reusable') else PACKAGING_DUTY_NON_REUSABLE
    return round(volume_hl_rounded * rate, 2)


def convert_alcohol_to_plato(alcohol_percentage):
    if alcohol_percentage:
        return round(alcohol_percentage / 0.4, 1)
    return None


def log_movement(ingredient_id=None, finished_good_id=None, movement_type='', quantity=0,
                 reference='', invoice_number='', batch_id=None, notes=''):
    conn = get_db()
    conn.execute(
        '''INSERT INTO inventory_movements 
           (ingredient_id, finished_good_id, movement_type, quantity, reference, invoice_number, batch_id, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
        (ingredient_id, finished_good_id, movement_type, quantity, reference, invoice_number, batch_id, notes)
    )
    conn.commit()
    conn.close()


def log_work_register(entry_type, ingredient_id, quantity, reference='', invoice_number='',
                      batch_id=None, entry_date=None, notes=''):
    conn = get_db()
    conn.execute(
        '''INSERT INTO work_register 
           (entry_type, ingredient_id, quantity, reference, invoice_number, batch_id, entry_date, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
        (entry_type, ingredient_id, quantity, reference, invoice_number, batch_id, 
         entry_date or datetime.now().date().isoformat(), notes)
    )
    conn.commit()
    conn.close()


def get_setting(key, default=''):
    conn = get_db()
    row = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
    conn.close()
    return row['value'] if row else default


def set_setting(key, value):
    conn = get_db()
    conn.execute(
        'INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)',
        (key, value)
    )
    conn.commit()
    conn.close()


def get_all_settings():
    conn = get_db()
    rows = conn.execute('SELECT key, value FROM settings').fetchall()
    conn.close()
    return {row['key']: row['value'] for row in rows}


# Translation dictionary (EN -> NL)
TRANSLATIONS_NL = {
    # Navigation
    'Dashboard': 'Dashboard',
    'Batches': 'Batches',
    'Ingredients': 'Ingrediënten',
    'Beer Types': 'Biertypes',
    'Equipment': 'Uitrusting',
    'Fermenters': 'Gistvaten',
    'Finished': 'Eindproduct',
    'Work Register': 'Werkregister',
    'Invoices': 'Facturen',
    'Losses': 'Verliezen',
    'Stock Cards': 'Voorraadfiches',
    'AC4 Report': 'AC4 Rapport',
    'Settings': 'Instellingen',
    
    # Common actions
    'Add': 'Toevoegen',
    'Save': 'Opslaan',
    'Delete': 'Verwijderen',
    'Cancel': 'Annuleren',
    'Edit': 'Bewerken',
    # Navigation groups
    'Production': 'Productie',
    'Inventory': 'Voorraad',
    'Administration': 'Administratie',
    'Reports': 'Rapporten',
    'Basislijst Report': 'Basislijst Rapport',
    'Print Report': 'Rapport afdrukken',
    'Auto from beer type': 'Automatisch van biertype',
    'Ingredients will be auto-deducted from recipe': 'Ingrediënten worden automatisch afgeschreven volgens recept',
    'Extra Raw Materials (packaging)': 'Extra grondstoffen (verpakking)',
    'Bottles, crown caps, extra yeast, sugar, etc. — deducted from inventory': 'Flessen, kroonsloten, extra gist, suiker, etc. — afgeschreven van voorraad',
    'WIP Stock Card': 'WIP Voorraadfiche',
    'Beer in fermenters (not yet finished)': 'Bier in gistvaten (nog niet afgewerkt)',
    'Select fermenter': 'Selecteer gistvat',
    'Voorraadfiche Gistvaten': 'Voorraadfiche Gistvaten',
    'Fermenter Contents (WIP)': 'Inhoud gistvaten (WIP)',
    'Are you sure?': 'Weet je het zeker?',
    'Upload': 'Uploaden',
    'Print': 'Afdrukken',
    'Calculate': 'Berekenen',
    
    # Dashboard / Index
    'Total Batches': 'Totaal batches',
    'Total Ingredients': 'Totaal ingrediënten',
    'Total Excise (BE)': 'Totale accijns (BE)',
    'Excise Duty Calculator': 'Accijnsberekenaar',
    'Volume (hl)': 'Volume (hl)',
    'Degrees Plato': 'Graden Plato',
    'Or Alcohol %': 'Of alcohol %',
    'Calculate Excise': 'Accijns berekenen',
    'Recent Batches': 'Recente batches',
    'No batches yet': 'Nog geen batches',
    'Add your first batch': 'Voeg je eerste batch toe',
    
    # Batches
    'Add New Batch': 'Nieuwe batch toevoegen',
    'Batch Number': 'Batchnummer',
    'Beer Name': 'Biernaam',
    'Beer Type (Basislijst)': 'Biertype (Basislijst)',
    'Select beer type': 'Selecteer biertype',
    'AC4 Number': 'AC4-nummer',
    'Alcohol % (if Plato unknown)': 'Alcohol % (indien Plato onbekend)',
    'Production Date': 'Productiedatum',
    'Add Batch': 'Batch toevoegen',
    'All Batches': 'Alle batches',
    'Beer Type': 'Biertype',
    'Volume (hl)': 'Volume (hl)',
    '° Plato': '° Plato',
    'Excise (EUR)': 'Accijns (EUR)',
    'No batches yet': 'Nog geen batches',
    
    # Ingredients
    'Add New Ingredient': 'Nieuw ingrediënt toevoegen',
    'Name': 'Naam',
    'Category': 'Categorie',
    'Malt': 'Mout',
    'Hops': 'Hop',
    'Yeast': 'Gist',
    'Other': 'Overig',
    'Unit': 'Eenheid',
    'kg': 'kg',
    'g': 'g',
    'l': 'l',
    'pcs': 'st',
    'Initial Quantity': 'Beginhoeveelheid',
    'Minimum Stock (alert threshold)': 'Minimale voorraad (waarschuwing)',
    'Add Ingredient': 'Ingrediënt toevoegen',
    'Inventory': 'Voorraad',
    'Min Stock': 'Min. voorraad',
    'Out of stock': 'Niet op voorraad',
    'Low stock': 'Lage voorraad',
    'In stock': 'Op voorraad',
    'No ingredients yet': 'Nog geen ingrediënten',
    
    # Beer Types / Basislijst
    'Add Beer Type (Basislijst)': 'Biertype (Basislijst) toevoegen',
    'Brewing Yield (%)': 'Brouwrendement (%)',
    'Description': 'Beschrijving',
    'Beer Type Base Lists (Recepten)': 'Biertype basislijsten (Recepten)',
    'These base lists define the raw materials needed per hectoliter': 'Deze basislijsten definiëren de grondstoffen per hectoliter',
    'Raw Material': 'Grondstof',
    'Qty per hl': 'Hoevl per hl',
    'No ingredients in recipe yet': 'Nog geen ingrediënten in recept',
    'Select...': 'Selecteer...',
    
    # Equipment
    'Add Equipment': 'Uitrusting toevoegen',
    'Type': 'Type',
    'Fermenter': 'Gistvat',
    'Brewing Kettle': 'Kookketel',
    'Filter': 'Filter',
    'Capacity (liters)': 'Capaciteit (liter)',
    'Serial Number': 'Serienummer',
    'Purchase Date': 'Aankoopdatum',
    'Equipment Registry': 'Uitrustingsregister',
    'Capacity': 'Capaciteit',
    'No equipment registered': 'Geen uitrusting geregistreerd',
    
    # Fermenters
    'Log Fermenter Transfer': 'Gistvatverplaatsing registratie',
    'Transfer Type': 'Type verplaatsing',
    'Fill (new beer into fermenter)': 'Vullen (nieuw bier in gistvat)',
    'Transfer (between fermenters)': 'Verplaatsen (tussen gistvaten)',
    'Drain (to packaging)': 'Aftappen (naar verpakking)',
    'From Fermenter (for transfers)': 'Van gistvat (voor verplaatsingen)',
    'None (fill or drain)': 'Geen (vullen of aftappen)',
    'To Fermenter': 'Naar gistvat',
    'Volume (liters)': 'Volume (liter)',
    'Transfer Date': 'Verplaatsingsdatum',
    'Notes': 'Notities',
    'Log Transfer': 'Verplaatsing registratie',
    'Fermenter Status': 'Gistvatstatus',
    'Fermenter': 'Gistvat',
    'Capacity': 'Capaciteit',
    'Current Volume': 'Huidig volume',
    'Fill %': 'Vul %',
    'Current Batch': 'Huidige batch',
    'Empty': 'Leeg',
    'Recent Transfers': 'Recente verplaatsingen',
    'From': 'Van',
    'To': 'Naar',
    'No transfers logged yet': 'Nog geen verplaatsingen',
    'No fermenters registered': 'Geen gistvaten geregistreerd',
    
    # Finished Goods
    'Add Finished Goods': 'Eindproduct toevoegen',
    'Batch': 'Batch',
    'Select batch': 'Selecteer batch',
    'Packaging Type': 'Verpakkingstype',
    'Bottle 33cl': 'Fles 33cl',
    'Bottle 75cl': 'Fles 75cl',
    'Barrel 20l': 'Fass 20l',
    'Barrel 30l': 'Fass 30l',
    'Add Finished Goods': 'Eindproduct toevoegen',
    'Finished Goods Inventory': 'Eindproductvoorraad',
    'Packaging': 'Verpakking',
    'No finished goods yet': 'Nog geen eindproducten',
    
    # Work Register
    'Work Register (Werkregister)': 'Werkregister',
    'All purchases and consumption of raw materials': 'Alle aankopen en verbruik van grondstoffen',
    'Type': 'Type',
    'purchase': 'aankoop',
    'consumption': 'verbruik',
    'Ingredient': 'Ingrediënt',
    'Reference': 'Referentie',
    'Invoice #': 'Factuurnr',
    'No work register entries': 'Nog geen werkregisterentries',
    
    # Invoices
    'Upload Invoice': 'Factuur uploaden',
    'Invoice Number': 'Factuurnummer',
    'Supplier': 'Leverancier',
    'Invoice Date': 'Factuurdatum',
    'Invoice File (PDF, image, or take photo)': 'Factuurbestand (PDF, afbeelding, of foto)',
    'On mobile: tap to take a photo or choose a file': 'Op mobiel: tik om foto te nemen of kies bestand',
    'Upload Invoice': 'Factuur uploaden',
    'AI will extract items, prices, batch numbers automatically': 'AI zal items, prijzen, batchnummers automatisch extraheren',
    'All Invoices': 'Alle facturen',
    'Extract with AI': 'Extraheren met AI',
    'No invoices yet': 'Nog geen facturen',
    'pending': 'in behandeling',
    'processed': 'verwerkt',
    
    # Losses
    'Register Loss / Damage': 'Verlies / schade registratie',
    'Loss Date': 'Verliesdatum',
    'Reason': 'Reden',
    'Breakage': 'Breuk',
    'Spillage': 'Verlies',
    'Contamination': 'Besmetting',
    'Expired': 'Verlopen',
    'Reported By': 'G”…rdurch',
    'Register Loss': 'Verlies registratie',
    'Loss Register': 'Verliesregister',
    'No losses registered': 'Geen verliezen geregistreerd',
    
    # Stock Cards
    'Print Stock Cards': 'Voorraadfiches afdrukken',
    'Voorraadfiche Grondstoffen': 'Voorraadfiche Grondstoffen',
    'Raw Materials Stock Card': 'Voorraadfiche Grondstoffen',
    'Raw Material': 'Grondstof',
    'Current Stock': 'Huidige voorraad',
    'Min Stock': 'Min. voorraad',
    'OK': 'OK',
    'Voorraadfiche Afgewerkte Producten': 'Voorraadfiche Afgewerkte Producten',
    'Finished Products Stock Card': 'Voorraadfiche Afgewerkte Producten',
    'No raw materials registered': 'Geen grondstoffen geregistreerd',
    'No finished products registered': 'Geen eindproducten geregistreerd',
    
    # AC4 Report
    'Print AC4 Report': 'AC4-rapport afdrukken',
    'Aangifte ten Verbruik (AC4)': 'Aangifte ten Verbruik (AC4)',
    'Excise Duty Declaration Report - Belgium': 'Accijnsaangifterapport - België',
    'Generated:': 'Gegenereerd:',
    'Total Excise Due': 'Totale verschuldigde accijns',
    'Note:': 'Opmerking:',
    'This report is for internal use': 'Dit rapport is voor intern gebruik',
    'The official AC4 declaration must be submitted': 'De officiële AC4-aangifte moet worden ingediend',
    'via the PLDA': 'via het PLDA-systeem',
    'by Thursday of the week following consumption': 'uiterlijk donderdag van de week following verbruik',
    'No batches to report': 'Geen batches om te rapporteren',
    
    # Settings
    'App Settings': 'Appinstellingen',
    'General': 'Algemeen',
    'App Name': 'Appnaam',
    'Theme': 'Thema',
    'Light': 'Licht',
    'Dark (Night Mode)': 'Donker (Nachtmodus)',
    'Language': 'Taal',
    'English': 'Engels',
    'Dutch': 'Nederlands',
    'Logo': 'Logo',
    'Company Information (for invoices)': 'Bedrijfsgegevens (voor facturen)',
    'Company Name': 'Bedrijfsnaam',
    'VAT / Enterprise Number': 'BTW / Ondernemingsnummer',
    'Address': 'Adres',
    'AI Invoice Extraction (Mistral AI)': 'AI Factuurverwerking (Mistral AI)',
    'Mistral API Key': 'Mistral API-sleutel',
    'Get from console.mistral.ai': 'Ophalen van console.mistral.ai',
    'Used to extract line items from uploaded invoices automatically': 'Wordt gebruikt om regelitems uit geüploade facturen automatisch te extraheren',
    'Email / SMTP (for sending invoices)': 'E-mail / SMTP (voor verzenden facturen)',
    'SMTP Host': 'SMTP-host',
    'SMTP Port': 'SMTP-poort',
    'SMTP Username': 'SMTP-gebruikersnaam',
    'SMTP Password': 'SMTP-wachtwoord',
    'From Email': 'Van e-mail',
    'Invoice Recipient (Billit inbox)': 'Factuurontvanger (Billit inbox)',
    'Save Settings': 'Instellingen opslaan',
    
    # Flash messages
    'added!': 'toegevoegd!',
    'already exists!': 'bestaat al!',
    'Settings saved!': 'Instellingen opgeslagen!',
    'Transfer logged:': 'Verplaatsing geregistreerd:',
    'Equipment linked to batch!': 'Uitrusting gekoppeld aan batch!',
    'Ingredient added to': 'Ingrediënt toegevoegd aan',
    'recipe!': 'recept!',
    'Ingredient removed from recipe!': 'Ingrediënt verwijderd uit recept!',
    'Loss registered!': 'Verlies geregistreerd!',
    'uploaded!': 'geüpload!',
    'No file selected': 'Geen bestand geselecteerd',
    'Invoice not found': 'Factuur niet gevonden',
    'Invoice file not found': 'Factuurbestand niet gevonden',
    'AI extraction failed:': 'AI-extractie mislukt:',
    'No items extracted from invoice': 'Geen items geëxtraheerd uit factuur',
    'items extracted from invoice!': 'items geëxtraheerd uit factuur!',
    'Mistral AI SDK not installed': 'Mistral AI SDK niet geïnstalleerd',
    'Mistral API key not configured': 'Mistral API-sleutel niet geconfigureerd',
    'Go to Settings and add your API key': 'Ga naar Instellingen en voeg je API-sleutel toe',
}


@app.template_filter('t')
def translate(text):
    """Translate text based on the language setting."""
    lang = get_setting('language', 'en')
    if lang == 'nl':
        return TRANSLATIONS_NL.get(text, text)
    return text


@app.context_processor
def inject_settings():
    return {
        'app_name': get_setting('app_name', 'Brewery Admin'),
        'theme': get_setting('theme', 'light'),
        'language': get_setting('language', 'en'),
        'logo_path': get_setting('logo_path', ''),
    }


@app.route('/')
def index():
    conn = get_db()
    batches = [dict(row) for row in conn.execute('SELECT * FROM batches ORDER BY production_date DESC').fetchall()]
    ingredients = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    finished = conn.execute('''
        SELECT fg.*, b.beer_name, b.batch_number 
        FROM finished_goods fg 
        JOIN batches b ON fg.batch_id = b.id 
        ORDER BY fg.created_at DESC
    ''').fetchall()
    equipment = conn.execute('SELECT * FROM equipment WHERE status = "active"').fetchall()
    
    total_excise = 0
    for b in batches:
        plato = b['plato_degrees'] or convert_alcohol_to_plato(b['alcohol_percentage'])
        excise, vol_rounded, plato_cat = calculate_belgian_excise(b['volume_hl'], plato, b['alcohol_percentage'])
        b['excise_calc'] = excise
        b['volume_rounded'] = vol_rounded
        b['plato_category'] = plato_cat
        if b['status'] == 'active':
            total_excise += excise
    
    conn.close()
    return render_template('index.html',
                           batches=batches,
                           ingredients=ingredients,
                           finished_goods=finished,
                           equipment=equipment,
                           total_excise=round(total_excise, 2),
                           packaging_types=PACKAGING_TYPES)


@app.route('/equipment')
def equipment():
    conn = get_db()
    items = conn.execute('SELECT * FROM equipment ORDER BY name').fetchall()
    conn.close()
    return render_template('equipment.html', equipment=items)


@app.route('/equipment/add', methods=['POST'])
def add_equipment():
    name = request.form['name']
    equipment_type = request.form['equipment_type']
    capacity_l = safe_float(request.form.get('capacity_l'))
    serial_number = request.form.get('serial_number', '')
    purchase_date = request.form.get('purchase_date', '')
    
    conn = get_db()
    conn.execute(
        '''INSERT INTO equipment (name, equipment_type, capacity_l, serial_number, purchase_date) 
           VALUES (?, ?, ?, ?, ?)''',
        (name, equipment_type, capacity_l, serial_number, purchase_date or None)
    )
    conn.commit()
    conn.close()
    flash(f'Equipment "{name}" added!', 'success')
    return redirect(url_for('equipment'))


@app.route('/fermenters')
def fermenters():
    conn = get_db()
    # Get all fermenter-type equipment
    fermenters_list = conn.execute(
        "SELECT * FROM equipment WHERE equipment_type = 'fermenter' ORDER BY name"
    ).fetchall()
    
    # Calculate current content per fermenter
    fermenter_status = []
    for f in fermenters_list:
        # Sum of transfers TO this fermenter minus transfers FROM this fermenter
        incoming = conn.execute('''
            SELECT COALESCE(SUM(volume_l), 0) as total 
            FROM fermenter_transfers 
            WHERE to_equipment_id = ?
        ''', (f['id'],)).fetchone()['total']
        outgoing = conn.execute('''
            SELECT COALESCE(SUM(volume_l), 0) as total 
            FROM fermenter_transfers 
            WHERE from_equipment_id = ?
        ''', (f['id'],)).fetchone()['total']
        current_volume = incoming - outgoing
        
        # Get current batch (most recent transfer to this fermenter)
        current_batch = conn.execute('''
            SELECT ft.*, b.batch_number, b.beer_name
            FROM fermenter_transfers ft
            JOIN batches b ON ft.batch_id = b.id
            WHERE ft.to_equipment_id = ?
            ORDER BY ft.transfer_date DESC, ft.created_at DESC
            LIMIT 1
        ''', (f['id'],)).fetchone()
        
        fermenter_status.append({
            'equipment': f,
            'current_volume_l': round(current_volume, 1),
            'capacity_l': f['capacity_l'],
            'current_batch': current_batch,
        })
    
    # Recent transfers
    recent_transfers = conn.execute('''
        SELECT ft.*, b.batch_number, b.beer_name,
               e_from.name as from_name, e_to.name as to_name
        FROM fermenter_transfers ft
        JOIN batches b ON ft.batch_id = b.id
        JOIN equipment e_to ON ft.to_equipment_id = e_to.id
        LEFT JOIN equipment e_from ON ft.from_equipment_id = e_from.id
        ORDER BY ft.transfer_date DESC, ft.created_at DESC
        LIMIT 20
    ''').fetchall()
    
    batches_list = conn.execute('SELECT id, batch_number, beer_name FROM batches ORDER BY batch_number DESC').fetchall()
    conn.close()
    
    return render_template('fermenters.html',
                           fermenter_status=fermenter_status,
                           recent_transfers=recent_transfers,
                           batches=batches_list,
                           fermenters_list=fermenters_list)


@app.route('/fermenters/transfer', methods=['POST'])
def add_fermenter_transfer():
    batch_id = int(request.form['batch_id'])
    from_equipment_id = int(request.form.get('from_equipment_id', 0)) or None
    to_equipment_id = int(request.form['to_equipment_id'])
    transfer_type = request.form['transfer_type']
    volume_l = float(request.form['volume_l'])
    transfer_date = request.form['transfer_date']
    notes = request.form.get('notes', '')
    
    conn = get_db()
    conn.execute(
        '''INSERT INTO fermenter_transfers 
           (batch_id, from_equipment_id, to_equipment_id, transfer_type, volume_l, transfer_date, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (batch_id, from_equipment_id, to_equipment_id, transfer_type, volume_l, transfer_date, notes)
    )
    conn.commit()
    
    # Get names for flash message
    batch = conn.execute('SELECT batch_number FROM batches WHERE id = ?', (batch_id,)).fetchone()
    to_eq = conn.execute('SELECT name FROM equipment WHERE id = ?', (to_equipment_id,)).fetchone()
    conn.close()
    
    flash(f'Transfer logged: {volume_l}L of {batch["batch_number"]} to {to_eq["name"]}', 'success')
    return redirect(url_for('fermenters'))


@app.route('/ingredients')
def ingredients():
    conn = get_db()
    items = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    conn.close()
    return render_template('ingredients.html', ingredients=items)


@app.route('/ingredients/add', methods=['POST'])
def add_ingredient():
    name = request.form['name']
    category = request.form['category']
    unit = request.form['unit']
    quantity = safe_float(request.form.get('quantity'), 0)
    min_stock = safe_float(request.form.get('min_stock'), 10)
    
    conn = get_db()
    conn.execute(
        'INSERT INTO ingredients (name, category, unit, quantity, min_stock) VALUES (?, ?, ?, ?, ?)',
        (name, category, unit, quantity, min_stock)
    )
    conn.commit()
    
    if quantity > 0:
        log_movement(ingredient_id=conn.execute('SELECT id FROM ingredients WHERE name = ?', (name,)).fetchone()['id'],
                     movement_type='purchase', quantity=quantity, notes='Initial stock')
        log_work_register('purchase', conn.execute('SELECT id FROM ingredients WHERE name = ?', (name,)).fetchone()['id'],
                          quantity, notes='Initial stock')
    conn.close()
    flash(f'Ingredient "{name}" added!', 'success')
    return redirect(url_for('ingredients'))


@app.route('/beer-types')
def beer_types():
    conn = get_db()
    types = [dict(row) for row in conn.execute('SELECT * FROM beer_types ORDER BY name').fetchall()]
    for bt in types:
        bt_ingredients = conn.execute('''
            SELECT bti.*, i.name as ingredient_name, i.unit
            FROM beer_type_ingredients bti
            JOIN ingredients i ON bti.ingredient_id = i.id
            WHERE bti.beer_type_id = ?
        ''', (bt['id'],)).fetchall()
        bt['ingredients'] = [dict(row) for row in bt_ingredients]
    ingredients_list = [dict(row) for row in conn.execute('SELECT id, name, unit FROM ingredients ORDER BY name').fetchall()]
    conn.close()
    return render_template('beer_types.html', beer_types=types, ingredients_list=ingredients_list)


@app.route('/beer-types/<int:beer_type_id>/ingredients/add', methods=['POST'])
def add_beer_type_ingredient(beer_type_id):
    ingredient_id = int(request.form['ingredient_id'])
    quantity_per_hl = float(request.form['quantity_per_hl'])
    
    conn = get_db()
    # Check if already exists
    existing = conn.execute(
        'SELECT id FROM beer_type_ingredients WHERE beer_type_id = ? AND ingredient_id = ?',
        (beer_type_id, ingredient_id)
    ).fetchone()
    if existing:
        conn.execute(
            'UPDATE beer_type_ingredients SET quantity_per_hl = ? WHERE id = ?',
            (quantity_per_hl, existing['id'])
        )
    else:
        conn.execute(
            'INSERT INTO beer_type_ingredients (beer_type_id, ingredient_id, quantity_per_hl) VALUES (?, ?, ?)',
            (beer_type_id, ingredient_id, quantity_per_hl)
        )
    conn.commit()
    
    bt = conn.execute('SELECT name FROM beer_types WHERE id = ?', (beer_type_id,)).fetchone()
    conn.close()
    flash(f'Ingredient added to {bt["name"]} recipe!', 'success')
    return redirect(url_for('beer_types'))


@app.route('/beer-types/<int:beer_type_id>/ingredients/<int:link_id>/delete', methods=['POST'])
def delete_beer_type_ingredient(beer_type_id, link_id):
    conn = get_db()
    conn.execute('DELETE FROM beer_type_ingredients WHERE id = ?', (link_id,))
    conn.commit()
    conn.close()
    flash('Ingredient removed from recipe!', 'success')
    return redirect(url_for('beer_types'))


@app.route('/beer-types/add', methods=['POST'])
def add_beer_type():
    name = request.form['name']
    plato_degrees = float(request.form['plato_degrees'])
    brewing_yield = safe_float(request.form.get('brewing_yield'))
    description = request.form.get('description', '')
    
    conn = get_db()
    try:
        conn.execute(
            'INSERT INTO beer_types (name, plato_degrees, brewing_yield, description) VALUES (?, ?, ?, ?)',
            (name, plato_degrees, brewing_yield, description)
        )
        conn.commit()
        flash(f'Beer type "{name}" added!', 'success')
    except sqlite3.IntegrityError:
        flash(f'Beer type "{name}" already exists!', 'error')
    conn.close()
    return redirect(url_for('beer_types'))


@app.route('/beer-types/<int:beer_type_id>/edit', methods=['POST'])
def edit_beer_type(beer_type_id):
    name = request.form['name']
    plato_degrees = float(request.form['plato_degrees'])
    brewing_yield = safe_float(request.form.get('brewing_yield'))
    description = request.form.get('description', '')
    
    conn = get_db()
    conn.execute(
        'UPDATE beer_types SET name = ?, plato_degrees = ?, brewing_yield = ?, description = ? WHERE id = ?',
        (name, plato_degrees, brewing_yield, description, beer_type_id)
    )
    conn.commit()
    conn.close()
    flash(f'Beer type "{name}" updated!', 'success')
    return redirect(url_for('beer_types'))


@app.route('/beer-types/<int:beer_type_id>/delete', methods=['POST'])
def delete_beer_type(beer_type_id):
    conn = get_db()
    conn.execute('DELETE FROM beer_type_ingredients WHERE beer_type_id = ?', (beer_type_id,))
    conn.execute('DELETE FROM beer_types WHERE id = ?', (beer_type_id,))
    conn.commit()
    conn.close()
    flash('Beer type deleted!', 'success')
    return redirect(url_for('beer_types'))


@app.route('/reports/basislijst')
def basislijst_report():
    conn = get_db()
    types = [dict(row) for row in conn.execute('SELECT * FROM beer_types ORDER BY name').fetchall()]
    for bt in types:
        bt_ingredients = conn.execute('''
            SELECT bti.*, i.name as ingredient_name, i.unit
            FROM beer_type_ingredients bti
            JOIN ingredients i ON bti.ingredient_id = i.id
            WHERE bti.beer_type_id = ?
        ''', (bt['id'],)).fetchall()
        bt['ingredients'] = [dict(row) for row in bt_ingredients]
    conn.close()
    return render_template('basislijst_report.html', beer_types=types)


@app.route('/reports/wip-stock')
def wip_stock():
    conn = get_db()
    # Get current contents of all fermenters, grouped by batch
    fermenters = conn.execute("SELECT * FROM equipment WHERE equipment_type = 'fermenter' ORDER BY name").fetchall()
    
    wip_data = []
    for f in fermenters:
        # Current volume in this fermenter
        incoming = conn.execute(
            'SELECT COALESCE(SUM(volume_l), 0) as total FROM fermenter_transfers WHERE to_equipment_id = ?',
            (f['id'],)
        ).fetchone()['total']
        outgoing = conn.execute(
            'SELECT COALESCE(SUM(volume_l), 0) as total FROM fermenter_transfers WHERE from_equipment_id = ?',
            (f['id'],)
        ).fetchone()['total']
        current_volume = incoming - outgoing
        
        if current_volume > 0:
            # Get the batch(es) in this fermenter
            batches_in = conn.execute('''
                SELECT ft.batch_id, b.batch_number, b.beer_name, b.plato_degrees,
                       SUM(ft.volume_l) as volume_in,
                       (SELECT COALESCE(SUM(volume_l), 0) FROM fermenter_transfers 
                        WHERE from_equipment_id = ? AND batch_id = ft.batch_id) as volume_out
                FROM fermenter_transfers ft
                JOIN batches b ON ft.batch_id = b.id
                WHERE ft.to_equipment_id = ?
                GROUP BY ft.batch_id
                HAVING volume_in - volume_out > 0
            ''', (f['id'], f['id'])).fetchall()
            
            for bi in batches_in:
                wip_data.append({
                    'fermenter_name': f['name'],
                    'fermenter_capacity': f['capacity_l'],
                    'batch_number': bi['batch_number'],
                    'beer_name': bi['beer_name'],
                    'plato_degrees': bi['plato_degrees'],
                    'volume_l': round(bi['volume_in'] - bi['volume_out'], 1),
                })
    
    conn.close()
    return render_template('wip_stock.html', wip_data=wip_data)


@app.route('/batches')
def batches():
    conn = get_db()
    items = [dict(row) for row in conn.execute('''
        SELECT b.*, bt.name as beer_type_name
        FROM batches b
        LEFT JOIN beer_types bt ON b.beer_type_id = bt.id
        ORDER BY b.production_date DESC
    ''').fetchall()]
    # Pre-calculate excise for each batch
    for b in items:
        plato = b['plato_degrees'] or convert_alcohol_to_plato(b['alcohol_percentage'])
        excise, vol_rounded, plato_cat = calculate_belgian_excise(b['volume_hl'], plato, b['alcohol_percentage'])
        b['excise_calc'] = excise
        b['volume_rounded'] = vol_rounded
        b['plato_category'] = plato_cat
    beer_types_list = conn.execute('SELECT id, name, plato_degrees FROM beer_types ORDER BY name').fetchall()
    fermenters_list = conn.execute("SELECT id, name, capacity_l FROM equipment WHERE equipment_type = 'fermenter' ORDER BY name").fetchall()
    conn.close()
    return render_template('batches.html', batches=items, beer_types_list=beer_types_list, fermenters_list=fermenters_list)


@app.route('/batches/add', methods=['POST'])
def add_batch():
    batch_number = request.form['batch_number']
    beer_name = request.form['beer_name']
    beer_type_id = int(request.form.get('beer_type_id', 0)) or None
    fermenter_id = int(request.form.get('fermenter_id', 0)) or None
    volume_hl = float(request.form['volume_hl'])
    alcohol_percentage = safe_float(request.form.get('alcohol_percentage'))
    plato_degrees = safe_float(request.form.get('plato_degrees'))
    production_date = request.form['production_date']
    
    # Auto-fill Plato from beer type if not provided
    conn = get_db()
    if beer_type_id and not plato_degrees:
        bt = conn.execute('SELECT plato_degrees FROM beer_types WHERE id = ?', (beer_type_id,)).fetchone()
        if bt:
            plato_degrees = bt['plato_degrees']
    
    if not plato_degrees and alcohol_percentage:
        plato_degrees = convert_alcohol_to_plato(alcohol_percentage)
    
    excise, _, _ = calculate_belgian_excise(volume_hl, plato_degrees, alcohol_percentage)
    
    try:
        cursor = conn.execute(
            '''INSERT INTO batches 
               (batch_number, beer_name, beer_type_id, volume_hl, alcohol_percentage, plato_degrees, production_date) 
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (batch_number, beer_name, beer_type_id, volume_hl, alcohol_percentage, plato_degrees, production_date)
        )
        batch_id = cursor.lastrowid
        
        # Link batch to fermenter and log initial fill
        if fermenter_id:
            conn.execute(
                'INSERT INTO batch_equipment (batch_id, equipment_id) VALUES (?, ?)',
                (batch_id, fermenter_id)
            )
            # Log initial fill: volume_hl * 100 = liters
            volume_l = volume_hl * 100
            conn.execute(
                '''INSERT INTO fermenter_transfers 
                   (batch_id, from_equipment_id, to_equipment_id, transfer_type, volume_l, transfer_date) 
                   VALUES (?, NULL, ?, 'fill', ?, ?)''',
                (batch_id, fermenter_id, volume_l, production_date)
            )
        
        # Auto-deduct ingredients from basislijst recipe
        if beer_type_id:
            recipe = conn.execute('''
                SELECT bti.ingredient_id, bti.quantity_per_hl, i.name, i.unit, i.quantity as current_stock
                FROM beer_type_ingredients bti
                JOIN ingredients i ON bti.ingredient_id = i.id
                WHERE bti.beer_type_id = ?
            ''', (beer_type_id,)).fetchall()
            
            for recipe_item in recipe:
                qty_needed = recipe_item['quantity_per_hl'] * volume_hl
                ingredient_id = recipe_item['ingredient_id']
                
                # Record batch ingredient usage
                conn.execute(
                    'INSERT INTO batch_ingredients (batch_id, ingredient_id, quantity_used) VALUES (?, ?, ?)',
                    (batch_id, ingredient_id, qty_needed)
                )
                
                # Deduct from inventory
                conn.execute(
                    'UPDATE ingredients SET quantity = quantity - ? WHERE id = ?',
                    (qty_needed, ingredient_id)
                )
                
                # Log movement (inline, same connection)
                conn.execute(
                    '''INSERT INTO inventory_movements 
                       (ingredient_id, movement_type, quantity, batch_id, notes) 
                       VALUES (?, 'consumption', ?, ?, ?)''',
                    (ingredient_id, qty_needed, batch_id, f'Basislijst recipe for {batch_number}')
                )
                
                # Log work register (inline, same connection)
                conn.execute(
                    '''INSERT INTO work_register 
                       (entry_type, ingredient_id, quantity, batch_id, entry_date, notes) 
                       VALUES ('consumption', ?, ?, ?, ?, ?)''',
                    (ingredient_id, qty_needed, batch_id, production_date, f'Basislijst recipe for {batch_number}')
                )
        
        conn.commit()
        flash(f'Batch "{batch_number}" added! Belgian excise: EUR {excise:.2f}', 'success')
    except sqlite3.IntegrityError:
        flash(f'Batch number "{batch_number}" already exists!', 'error')
    conn.close()
    return redirect(url_for('batches'))


@app.route('/batches/<int:batch_id>/equipment', methods=['POST'])
def add_batch_equipment(batch_id):
    equipment_id = int(request.form['equipment_id'])
    start_date = request.form.get('start_date', '')
    end_date = request.form.get('end_date', '')
    notes = request.form.get('notes', '')
    
    conn = get_db()
    conn.execute(
        '''INSERT INTO batch_equipment (batch_id, equipment_id, start_date, end_date, notes) 
           VALUES (?, ?, ?, ?, ?)''',
        (batch_id, equipment_id, start_date or None, end_date or None, notes)
    )
    conn.commit()
    conn.close()
    flash('Equipment linked to batch!', 'success')
    return redirect(url_for('batches'))


@app.route('/finished-goods')
def finished_goods():
    conn = get_db()
    items = conn.execute('''
        SELECT fg.*, b.beer_name, b.batch_number, b.ac4_number, b.plato_degrees
        FROM finished_goods fg
        JOIN batches b ON fg.batch_id = b.id
        ORDER BY fg.created_at DESC
    ''').fetchall()
    batches_list = conn.execute('SELECT id, batch_number, beer_name, plato_degrees FROM batches ORDER BY batch_number DESC').fetchall()
    ingredients_list = conn.execute('SELECT id, name, unit, quantity FROM ingredients ORDER BY name').fetchall()
    conn.close()
    return render_template('finished.html', 
                           finished_goods=items,
                           batches=batches_list,
                           ingredients_list=ingredients_list,
                           packaging_types=PACKAGING_TYPES)


@app.route('/finished-goods/add', methods=['POST'])
def add_finished_good():
    batch_id = int(request.form['batch_id'])
    packaging_type = request.form['packaging_type']
    quantity = int(request.form['quantity'])
    ac4_number = request.form.get('ac4_number', '')
    
    conn = get_db()
    cursor = conn.execute(
        'INSERT INTO finished_goods (batch_id, packaging_type, quantity, ac4_number) VALUES (?, ?, ?, ?)',
        (batch_id, packaging_type, quantity, ac4_number)
    )
    fg_id = cursor.lastrowid
    
    batch = conn.execute('SELECT batch_number, plato_degrees, beer_name FROM batches WHERE id = ?', (batch_id,)).fetchone()
    
    # Process extra raw materials from form (ingredient_X_quantity_Y pattern)
    extra_ingredients = []
    for key in request.form:
        if key.startswith('extra_ingredient_'):
            ingredient_id = int(key.replace('extra_ingredient_', ''))
            qty_key = f'extra_qty_{ingredient_id}'
            qty = safe_float(request.form.get(qty_key))
            if qty and qty > 0:
                extra_ingredients.append((ingredient_id, qty))
    
    for ingredient_id, qty in extra_ingredients:
        # Deduct from inventory
        conn.execute('UPDATE ingredients SET quantity = quantity - ? WHERE id = ?', (qty, ingredient_id))
        # Log movement (inline, same connection)
        conn.execute(
            '''INSERT INTO inventory_movements 
               (ingredient_id, movement_type, quantity, batch_id, notes) 
               VALUES (?, 'consumption', ?, ?, ?)''',
            (ingredient_id, qty, batch_id, f'Packaging for finished good (fg_id={fg_id})')
        )
        # Log work register (inline, same connection)
        conn.execute(
            '''INSERT INTO work_register 
               (entry_type, ingredient_id, quantity, batch_id, entry_date, notes) 
               VALUES ('consumption', ?, ?, ?, ?, ?)''',
            (ingredient_id, qty, batch_id, datetime.now().date().isoformat(), 'Packaging material for finished good')
        )
    
    # Auto-create drain transfer from fermenter where batch currently is
    pkg = PACKAGING_TYPES.get(packaging_type, {})
    pkg_volume_l = pkg.get('volume_l', 0)
    drain_volume_l = quantity * pkg_volume_l
    
    if drain_volume_l > 0:
        # Find the fermenter where this batch currently is (most recent transfer TO)
        current_fermenter = conn.execute('''
            SELECT to_equipment_id FROM fermenter_transfers 
            WHERE batch_id = ? 
            ORDER BY transfer_date DESC, created_at DESC 
            LIMIT 1
        ''', (batch_id,)).fetchone()
        
        if current_fermenter:
            conn.execute(
                '''INSERT INTO fermenter_transfers 
                   (batch_id, from_equipment_id, to_equipment_id, transfer_type, volume_l, transfer_date, notes) 
                   VALUES (?, ?, NULL, 'drain', ?, ?, ?)''',
                (batch_id, current_fermenter['to_equipment_id'], drain_volume_l, 
                 datetime.now().date().isoformat(), f'Drain for finished good: {quantity}x {packaging_type}')
            )
    
    conn.commit()
    conn.close()
    
    log_movement(finished_good_id=fg_id, movement_type='production', quantity=quantity,
                 batch_id=batch_id, notes=f'Produced {packaging_type}')
    
    pkg_name = PACKAGING_TYPES.get(packaging_type, {}).get('name', packaging_type)
    plato = batch['plato_degrees'] or '-'
    flash(f'Added {quantity}x {pkg_name} for batch {batch["batch_number"]} ({plato}° Plato)', 'success')
    return redirect(url_for('finished_goods'))


@app.route('/work-register')
def work_register():
    conn = get_db()
    entries = conn.execute('''
        SELECT wr.*, i.name as ingredient_name, i.unit, b.batch_number
        FROM work_register wr
        JOIN ingredients i ON wr.ingredient_id = i.id
        LEFT JOIN batches b ON wr.batch_id = b.id
        ORDER BY wr.entry_date DESC, wr.created_at DESC
    ''').fetchall()
    conn.close()
    return render_template('work_register.html', entries=entries)


@app.route('/reports/stock-cards')
def stock_cards():
    conn = get_db()
    ingredients_list = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    finished = conn.execute('''
        SELECT fg.*, b.beer_name, b.batch_number, b.ac4_number
        FROM finished_goods fg
        JOIN batches b ON fg.batch_id = b.id
        ORDER BY b.batch_number, fg.packaging_type
    ''').fetchall()
    
    # Fermenter contents (WIP)
    fermenters = conn.execute("SELECT * FROM equipment WHERE equipment_type = 'fermenter' ORDER BY name").fetchall()
    fermenter_status = []
    for f in fermenters:
        incoming = conn.execute(
            'SELECT COALESCE(SUM(volume_l), 0) as total FROM fermenter_transfers WHERE to_equipment_id = ?',
            (f['id'],)
        ).fetchone()['total']
        outgoing = conn.execute(
            'SELECT COALESCE(SUM(volume_l), 0) as total FROM fermenter_transfers WHERE from_equipment_id = ?',
            (f['id'],)
        ).fetchone()['total']
        current_volume = incoming - outgoing
        current_batch = conn.execute('''
            SELECT ft.*, b.batch_number, b.beer_name
            FROM fermenter_transfers ft
            JOIN batches b ON ft.batch_id = b.id
            WHERE ft.to_equipment_id = ?
            ORDER BY ft.transfer_date DESC, ft.created_at DESC
            LIMIT 1
        ''', (f['id'],)).fetchone()
        fermenter_status.append({
            'name': f['name'],
            'capacity_l': f['capacity_l'],
            'current_volume_l': round(current_volume, 1),
            'current_batch': dict(current_batch) if current_batch else None,
        })
    
    conn.close()
    return render_template('stock_cards.html',
                           ingredients=ingredients_list,
                           finished_goods=finished,
                           fermenter_status=fermenter_status,
                           packaging_types=PACKAGING_TYPES)


@app.route('/reports/ac4')
def ac4_report():
    conn = get_db()
    batches = conn.execute('SELECT * FROM batches ORDER BY production_date').fetchall()
    conn.close()
    
    report_data = []
    total_excise = 0
    for b in batches:
        plato = b['plato_degrees'] or convert_alcohol_to_plato(b['alcohol_percentage'])
        excise, vol_rounded, plato_cat = calculate_belgian_excise(b['volume_hl'], plato, b['alcohol_percentage'])
        total_excise += excise
        report_data.append({
            'batch_number': b['batch_number'],
            'beer_name': b['beer_name'],
            'ac4_number': b['ac4_number'],
            'volume_hl': vol_rounded,
            'plato_degrees': plato_cat,
            'excise': round(excise, 2),
            'production_date': b['production_date'],
        })
    
    return render_template('ac4_report.html',
                           batches=report_data,
                           total_excise=round(total_excise, 2))


@app.route('/losses')
def losses():
    conn = get_db()
    items = conn.execute('''
        SELECT il.*, i.name as ingredient_name, fg.packaging_type, b.batch_number
        FROM inventory_losses il
        LEFT JOIN ingredients i ON il.ingredient_id = i.id
        LEFT JOIN finished_goods fg ON il.finished_good_id = fg.id
        LEFT JOIN batches b ON fg.batch_id = b.id
        ORDER BY il.loss_date DESC
    ''').fetchall()
    conn.close()
    return render_template('losses.html', losses=items)


@app.route('/losses/add', methods=['POST'])
def add_loss():
    ingredient_id = int(request.form.get('ingredient_id', 0)) or None
    finished_good_id = int(request.form.get('finished_good_id', 0)) or None
    quantity = float(request.form['quantity'])
    reason = request.form['reason']
    reported_by = request.form.get('reported_by', '')
    loss_date = request.form['loss_date']
    notes = request.form.get('notes', '')
    
    conn = get_db()
    conn.execute(
        '''INSERT INTO inventory_losses 
           (ingredient_id, finished_good_id, quantity, reason, reported_by, loss_date, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?)''',
        (ingredient_id, finished_good_id, quantity, reason, reported_by, loss_date, notes)
    )
    
    # Update stock
    if ingredient_id:
        conn.execute('UPDATE ingredients SET quantity = quantity - ? WHERE id = ?', (quantity, ingredient_id))
    conn.commit()
    conn.close()
    
    log_movement(ingredient_id=ingredient_id, finished_good_id=finished_good_id,
                 movement_type='loss', quantity=quantity, notes=reason)
    
    flash('Loss registered!', 'success')
    return redirect(url_for('losses'))


@app.route('/invoices')
def invoices():
    conn = get_db()
    items = conn.execute('SELECT * FROM invoices ORDER BY created_at DESC').fetchall()
    conn.close()
    return render_template('invoices.html', invoices=items)


@app.route('/invoices/upload', methods=['POST'])
def upload_invoice():
    if 'file' not in request.files:
        flash('No file selected', 'error')
        return redirect(url_for('invoices'))
    
    file = request.files['file']
    if file.filename == '':
        flash('No file selected', 'error')
        return redirect(url_for('invoices'))
    
    invoice_number = request.form.get('invoice_number', '')
    supplier = request.form.get('supplier', '')
    invoice_date = request.form.get('invoice_date', '')
    
    filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}"
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    file.save(filepath)
    
    conn = get_db()
    try:
        conn.execute(
            '''INSERT INTO invoices (invoice_number, supplier, invoice_date, file_path) 
               VALUES (?, ?, ?, ?)''',
            (invoice_number, supplier, invoice_date, filepath)
        )
        conn.commit()
        flash(f'Invoice "{invoice_number}" uploaded!', 'success')
    except sqlite3.IntegrityError:
        flash(f'Invoice number "{invoice_number}" already exists!', 'error')
    conn.close()
    return redirect(url_for('invoices'))


def extract_invoice_with_ai(filepath):
    """Use Mistral AI to extract line items from an invoice document.
    Returns a list of extracted items with description, quantity, unit_price.
    """
    if not MISTRAL_AVAILABLE:
        return None, 'Mistral AI SDK not installed'
    
    api_key = get_setting('mistral_api_key', '')
    if not api_key:
        return None, 'Mistral API key not configured. Go to Settings and add your API key.'
    
    try:
        client = Mistral(api_key=api_key)
        
        # Upload the file
        with open(filepath, 'rb') as f:
            uploaded_file = client.files.upload(
                file={
                    "file_name": os.path.basename(filepath),
                    "content": f.read(),
                },
                purpose='ocr'
            )
        
        # Get signed URL for the file
        signed_url = client.files.get_signed_url(file_id=uploaded_file.id)
        
        # Process with Mistral OCR / document AI
        ocr_response = client.ocr.process(
            model="mistral-ocr-latest",
            document={
                "type": "document_url",
                "document_url": signed_url.url
            }
        )
        
        # Extract text from OCR response
        text_content = ""
        for page in ocr_response.pages:
            text_content += page.markdown + "\n"
        
        # Use chat completion to extract structured data
        chat_response = client.chat.complete(
            model="mistral-small-latest",
            messages=[
                {
                    "role": "system",
                    "content": """You are an invoice data extraction assistant for a brewery.
                    Extract line items from the invoice text. For each item, provide:
                    - description: the item name/description
                    - quantity: the numeric quantity
                    - unit: the unit (kg, g, l, pcs, etc.)
                    - unit_price: the price per unit (if available)
                    
                    Return a JSON array of objects with these fields.
                    Only extract actual line items, not totals or headers."""
                },
                {
                    "role": "user",
                    "content": f"Extract line items from this invoice:\n\n{text_content}"
                }
            ],
            response_format={"type": "json_object"}
        )
        
        import json
        result = json.loads(chat_response.choices[0].message.content)
        items = result.get('items', result.get('line_items', []))
        return items, None
        
    except Exception as e:
        return None, str(e)


@app.route('/invoices/<int:invoice_id>/extract', methods=['POST'])
def extract_invoice(invoice_id):
    conn = get_db()
    invoice = conn.execute('SELECT * FROM invoices WHERE id = ?', (invoice_id,)).fetchone()
    
    if not invoice:
        conn.close()
        flash('Invoice not found', 'error')
        return redirect(url_for('invoices'))
    
    filepath = invoice['file_path']
    if not os.path.exists(filepath):
        conn.close()
        flash('Invoice file not found', 'error')
        return redirect(url_for('invoices'))
    
    items, error = extract_invoice_with_ai(filepath)
    
    if error:
        conn.close()
        flash(f'AI extraction failed: {error}', 'error')
        return redirect(url_for('invoices'))
    
    if not items:
        conn.close()
        flash('No items extracted from invoice', 'error')
        return redirect(url_for('invoices'))
    
    # Process extracted items
    extracted_count = 0
    for item in items:
        description = item.get('description', '')
        quantity = float(item.get('quantity', 0))
        unit = item.get('unit', 'kg')
        unit_price = float(item.get('unit_price', 0))
        
        if not description or quantity <= 0:
            continue
        
        # Try to find matching ingredient
        ingredient = conn.execute(
            'SELECT * FROM ingredients WHERE LOWER(name) LIKE ?',
            (f'%{description.lower()}%',)
        ).fetchone()
        
        if ingredient:
            ingredient_id = ingredient['id']
            # Update stock
            conn.execute(
                'UPDATE ingredients SET quantity = quantity + ? WHERE id = ?',
                (quantity, ingredient_id)
            )
        else:
            # Create new ingredient
            cursor = conn.execute(
                'INSERT INTO ingredients (name, category, unit, quantity) VALUES (?, ?, ?, ?)',
                (description, 'other', unit, quantity)
            )
            ingredient_id = cursor.lastrowid
        
        # Create invoice item
        total_price = quantity * unit_price
        conn.execute(
            '''INSERT INTO invoice_items 
               (invoice_id, description, quantity, unit_price, total_price, ingredient_id)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (invoice_id, description, quantity, unit_price, total_price, ingredient_id)
        )
        
        # Log movement and work register
        log_movement(ingredient_id=ingredient_id, movement_type='purchase',
                     quantity=quantity, invoice_number=invoice['invoice_number'],
                     notes=f'AI extracted from invoice')
        log_work_register('purchase', ingredient_id, quantity,
                          invoice_number=invoice['invoice_number'],
                          notes='AI extracted from invoice')
        
        extracted_count += 1
    
    # Update invoice status
    conn.execute(
        'UPDATE invoices SET status = ? WHERE id = ?',
        ('processed', invoice_id)
    )
    conn.commit()
    conn.close()
    
    flash(f'AI extracted {extracted_count} items from invoice!', 'success')
    return redirect(url_for('invoices'))


@app.route('/api/excise-calculator', methods=['POST'])
def excise_calculator():
    data = request.json
    volume_hl = float(data.get('volume_hl', 0))
    plato = float(data.get('plato_degrees', 0)) or None
    alcohol = float(data.get('alcohol_percentage', 0)) or None
    excise, vol_rounded, plato_cat = calculate_belgian_excise(volume_hl, plato, alcohol)
    return jsonify({'excise': excise, 'volume_hl': vol_rounded, 'plato_category': plato_cat})


@app.route('/settings')
def settings_page():
    settings = get_all_settings()
    return render_template('settings.html', settings=settings)


@app.route('/settings/save', methods=['POST'])
def save_settings():
    # Text settings
    text_fields = ['app_name', 'smtp_host', 'smtp_port', 'smtp_user', 'smtp_password',
                   'smtp_from', 'invoice_recipient', 'mistral_api_key', 'company_name', 'company_vat', 'company_address']
    for field in text_fields:
        value = request.form.get(field, '')
        set_setting(field, value)
    
    # Theme
    theme = request.form.get('theme', 'light')
    set_setting('theme', theme)
    
    # Language
    language = request.form.get('language', 'en')
    set_setting('language', language)
    
    # Logo upload
    if 'logo' in request.files:
        logo_file = request.files['logo']
        if logo_file.filename:
            ext = logo_file.filename.rsplit('.', 1)[-1].lower()
            if ext in ['png', 'jpg', 'jpeg', 'gif', 'svg']:
                filename = f'logo.{ext}'
                filepath = os.path.join(LOGO_FOLDER, filename)
                logo_file.save(filepath)
                set_setting('logo_path', f'/static/logo/{filename}')
    
    flash('Settings saved!', 'success')
    return redirect(url_for('settings_page'))


if __name__ == '__main__':
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)
