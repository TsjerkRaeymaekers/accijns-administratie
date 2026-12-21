#!/usr/bin/env python3
"""Brewery inventory and excise duty administration."""

import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify

app = Flask(__name__)
app.secret_key = 'brewery-secret-key-change-in-production'
DATABASE = 'brewery.db'

# Excise duty rate perhl per degree of alcohol (EUR)
# Based on Dutch excise tariffs for beer
EXCISE_RATE_PER_HL_DEGREE = 17.53


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_number TEXT UNIQUE NOT NULL,
            beer_name TEXT NOT NULL,
            volume_hl REAL NOT NULL,
            alcohol_percentage REAL NOT NULL,
            production_date DATE NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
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
    c.execute('''
        CREATE TABLE IF NOT EXISTS inventory_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ingredient_id INTEGER NOT NULL,
            movement_type TEXT NOT NULL,
            quantity REAL NOT NULL,
            reference TEXT,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
        )
    ''')
    conn.commit()
    conn.close()


def calculate_excise(volume_hl, alcohol_percentage):
    """Calculate excise duty in EUR.
    Dutch beer excise: rate per hl per degree of alcohol.
    """
    return volume_hl * alcohol_percentage * EXCISE_RATE_PER_HL_DEGREE


@app.route('/')
def index():
    conn = get_db()
    batches = conn.execute('SELECT * FROM batches ORDER BY production_date DESC').fetchall()
    ingredients = conn.execute('SELECT * FROM ingredients ORDER BY name').fetchall()
    
    total_excise = 0
    for b in batches:
        if b['status'] == 'active':
            total_excise += calculate_excise(b['volume_hl'], b['alcohol_percentage'])
    
    conn.close()
    return render_template('index.html', 
                           batches=batches, 
                           ingredients=ingredients,
                           total_excise=round(total_excise, 2))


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
    
    conn = get_db()
    conn.execute(
        'INSERT INTO ingredients (name, category, unit, quantity) VALUES (?, ?, ?, ?)',
        (name, category, unit, quantity)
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
    volume_hl = float(request.form['volume_hl'])
    alcohol_percentage = float(request.form['alcohol_percentage'])
    production_date = request.form['production_date']
    
    excise = calculate_excise(volume_hl, alcohol_percentage)
    
    conn = get_db()
    try:
        conn.execute(
            '''INSERT INTO batches 
               (batch_number, beer_name, volume_hl, alcohol_percentage, production_date) 
               VALUES (?, ?, ?, ?, ?)''',
            (batch_number, beer_name, volume_hl, alcohol_percentage, production_date)
        )
        conn.commit()
        flash(f'Batch "{batch_number}" added! Excise duty: €{excise:.2f}', 'success')
    except sqlite3.IntegrityError:
        flash(f'Batch number "{batch_number}" already exists!', 'error')
    conn.close()
    return redirect(url_for('batches'))


@app.route('/api/excise-calculator', methods=['POST'])
def excise_calculator():
    data = request.json
    volume_hl = float(data.get('volume_hl', 0))
    alcohol_percentage = float(data.get('alcohol_percentage', 0))
    excise = calculate_excise(volume_hl, alcohol_percentage)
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
