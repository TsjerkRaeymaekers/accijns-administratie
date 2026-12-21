#!/usr/bin/env python3
"""Brewery inventory and excise duty administration - Belgium."""

import sqlite3
import os
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file

app = Flask(__name__)
app.secret_key = 'brewery-secret-key-change-in-production'
DATABASE = 'brewery.db'
UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# Belgian excise rates for beer (per hl per degree)
# Belgium uses degrees Plato. Standard rate, verify with FOD Financien.
BELGIAN_EXCISE_RATE_PLATO = 0.748  # EUR per hl per degree Plato
BELGIAN_EXCISE_RATE_ALCOHOL = 1.87  # EUR per hl per degree alcohol

# Packaging types for finished beer
PACKAGING_TYPES = {
    'bottle_33cl': {'name': 'Bottle 33cl', 'volume_l': 0.33},
    'bottle_75cl': {'name': 'Bottle 75cl', 'volume_l': 0.75},
    'barrel_20l': {'name': 'Barrel 20l', 'volume_l': 20},
    'barrel_30l': {'name': 'Barrel 30l', 'volume_l': 30},
}


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()
    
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
    
    # Batches with AC4 number and Plato degrees
    c.execute('''
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_number TEXT UNIQUE NOT NULL,
            beer_name TEXT NOT NULL,
            ac4_number TEXT,
            volume_hl REAL NOT NULL,
            alcohol_percentage REAL,
            plato_degrees REAL,
            production_date DATE NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Batch ingredients (recipe)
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
    
    # Finished goods inventory (packaged beer)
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
    
    # Inventory movements (purchases, usage, sales)
    c.execute('''
        CREATE TABLE IF NOT EXISTS inventory_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ingredient_id INTEGER,
            finished_good_id INTEGER,
            movement_type TEXT NOT NULL,
            quantity REAL NOT NULL,
            reference TEXT,
            invoice_number TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Invoices (uploaded documents)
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
    
    # Invoice line items (extracted by AI)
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
    
    conn.commit()
    conn.close()


def calculate_belgian_excise(volume_hl, plato_degrees=None, alcohol_percentage=None):
    """Calculate Belgian excise duty in EUR.
    Belgium uses degrees Plato for beer. Falls back to alcohol % if Plato not available.
    """
    if plato_degrees:
        return volume_hl * plato_degrees * BELGIAN_EXCISE_RATE_PLATO
    elif alcohol_percentage:
        return volume_hl * alcohol_percentage * BELGIAN_EXCISE_RATE_ALCOHOL
    return 0


def convert_alcohol_to_plato(alcohol_percentage):
    """Approximate conversion: Plato ~ alcohol% / 0.4 (rough estimate)."""
    if alcohol_percentage:
        return round(alcohol_percentage / 0.4, 1)
    return None


@app.route('/')
def index():
    conn = get_db()
    batches = conn.execute('SELECT * FROM batches ORDER BY production_date DESC').fetchall()
    ingredients = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    finished = conn.execute('''
        SELECT fg.*, b.beer_name, b.batch_number 
        FROM finished_goods fg 
        JOIN batches b ON fg.batch_id = b.id 
        ORDER BY fg.created_at DESC
    ''').fetchall()
    
    total_excise = 0
    for b in batches:
        if b['status'] == 'active':
            plato = b['plato_degrees'] or convert_alcohol_to_plato(b['alcohol_percentage'])
            total_excise += calculate_belgian_excise(b['volume_hl'], plato, b['alcohol_percentage'])
    
    conn.close()
    return render_template('index.html',
                           batches=batches,
                           ingredients=ingredients,
                           finished_goods=finished,
                           total_excise=round(total_excise, 2),
                           packaging_types=PACKAGING_TYPES)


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
    quantity = float(request.form.get('quantity', 0))
    min_stock = float(request.form.get('min_stock', 10))
    
    conn = get_db()
    conn.execute(
        'INSERT INTO ingredients (name, category, unit, quantity, min_stock) VALUES (?, ?, ?, ?, ?)',
        (name, category, unit, quantity, min_stock)
    )
    conn.commit()
    conn.close()
    
    flash(f'Ingredient "{name}" added!', 'success')
    return redirect(url_for('ingredients'))


@app.route('/batches')
def batches():
    conn = get_db()
    items = conn.execute('SELECT * FROM batches ORDER BY production_date DESC').fetchall()
    conn.close()
    return render_template('batches.html', batches=items)


@app.route('/batches/add', methods=['POST'])
def add_batch():
    batch_number = request.form['batch_number']
    beer_name = request.form['beer_name']
    ac4_number = request.form.get('ac4_number', '')
    volume_hl = float(request.form['volume_hl'])
    alcohol_percentage = float(request.form.get('alcohol_percentage', 0)) or None
    plato_degrees = float(request.form.get('plato_degrees', 0)) or None
    production_date = request.form['production_date']
    
    # Auto-convert alcohol to plato if not provided
    if not plato_degrees and alcohol_percentage:
        plato_degrees = convert_alcohol_to_plato(alcohol_percentage)
    
    excise = calculate_belgian_excise(volume_hl, plato_degrees, alcohol_percentage)
    
    conn = get_db()
    try:
        cursor = conn.execute(
            '''INSERT INTO batches 
               (batch_number, beer_name, ac4_number, volume_hl, alcohol_percentage, plato_degrees, production_date) 
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (batch_number, beer_name, ac4_number, volume_hl, alcohol_percentage, plato_degrees, production_date)
        )
        batch_id = cursor.lastrowid
        conn.commit()
        flash(f'Batch "{batch_number}" added! Belgian excise: EUR {excise:.2f}', 'success')
    except sqlite3.IntegrityError:
        flash(f'Batch number "{batch_number}" already exists!', 'error')
    conn.close()
    return redirect(url_for('batches'))


@app.route('/finished-goods')
def finished_goods():
    conn = get_db()
    items = conn.execute('''
        SELECT fg.*, b.beer_name, b.batch_number, b.ac4_number
        FROM finished_goods fg
        JOIN batches b ON fg.batch_id = b.id
        ORDER BY fg.created_at DESC
    ''').fetchall()
    batches_list = conn.execute('SELECT id, batch_number, beer_name FROM batches ORDER BY batch_number DESC').fetchall()
    conn.close()
    return render_template('finished.html', 
                           finished_goods=items,
                           batches=batches_list,
                           packaging_types=PACKAGING_TYPES)


@app.route('/finished-goods/add', methods=['POST'])
def add_finished_good():
    batch_id = int(request.form['batch_id'])
    packaging_type = request.form['packaging_type']
    quantity = int(request.form['quantity'])
    ac4_number = request.form.get('ac4_number', '')
    
    conn = get_db()
    conn.execute(
        'INSERT INTO finished_goods (batch_id, packaging_type, quantity, ac4_number) VALUES (?, ?, ?, ?)',
        (batch_id, packaging_type, quantity, ac4_number)
    )
    conn.commit()
    
    # Get batch info for flash message
    batch = conn.execute('SELECT batch_number FROM batches WHERE id = ?', (batch_id,)).fetchone()
    conn.close()
    
    pkg_name = PACKAGING_TYPES.get(packaging_type, {}).get('name', packaging_type)
    flash(f'Added {quantity}x {pkg_name} for batch {batch["batch_number"]}', 'success')
    return redirect(url_for('finished_goods'))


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
    
    # Save file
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
        flash(f'Invoice "{invoice_number}" uploaded! AI extraction coming soon.', 'success')
    except sqlite3.IntegrityError:
        flash(f'Invoice number "{invoice_number}" already exists!', 'error')
    conn.close()
    
    return redirect(url_for('invoices'))


@app.route('/api/excise-calculator', methods=['POST'])
def excise_calculator():
    data = request.json
    volume_hl = float(data.get('volume_hl', 0))
    plato = float(data.get('plato_degrees', 0)) or None
    alcohol = float(data.get('alcohol_percentage', 0)) or None
    excise = calculate_belgian_excise(volume_hl, plato, alcohol)
    return jsonify({'excise': round(excise, 2)})


@app.route('/api/inventory')
def api_inventory():
    conn = get_db()
    items = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    result = [dict(row) for row in items]
    conn.close()
    return jsonify(result)


if __name__ == '__main__':
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)
