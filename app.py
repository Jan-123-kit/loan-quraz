from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask_mysqldb import MySQL
import MySQLdb.cursors
import re
from datetime import datetime

# --- CONFIGURATION ---
import os
from flask import Flask, render_template, request, redirect, url_for, session, flash
import mysql.connector
from mysql.connector import Error
from dotenv import load_dotenv

load_dotenv()  # loads .env locally (not used on Render)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret")

# read DB connection from environment variables
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_USER = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = os.getenv("DB_NAME", "loan_quraz_db")

def get_db_connection():
    return mysql.connector.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        # if your cloud DB requires SSL you'll add ssl_ca or ssl options here
    )


# ---------------------- UTILITY FUNCTIONS ----------------------
def is_logged_in():
    return 'loggedin' in session

# ---------------------- ROUTES ----------------------

@app.route('/')
def home():
    if is_logged_in():
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

# ---------- LOGIN PAGE ----------
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST' and 'email' in request.form and 'password' in request.form:
        email = request.form['email']
        password = request.form['password']

        cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
        cursor.execute('SELECT * FROM users WHERE email = %s AND password = %s', (email, password))
        user = cursor.fetchone()
        cursor.close()

        if user:
            session['loggedin'] = True
            session['id'] = user['id']
            session['name'] = user['name']
            flash(f'Welcome back, {user["name"]}!', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('Incorrect email or password!', 'danger')

    return render_template('login.html')

# ---------- SIGNUP PAGE ----------
@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST' and 'name' in request.form and 'email' in request.form and 'password' in request.form:
        name = request.form['name']
        email = request.form['email']
        password = request.form['password']

        cursor = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
        cursor.execute('SELECT * FROM users WHERE email = %s', (email,))
        account = cursor.fetchone()
        cursor.close()

        if account:
            flash('Email already exists!', 'danger')
        elif not re.match(r'[^@]+@[^@]+\.[^@]+', email):
            flash('Invalid email address!', 'danger')
        elif not name or not password:
            flash('Please fill out all fields!', 'danger')
        else:
            cursor = mysql.connection.cursor()
            cursor.execute('INSERT INTO users (name, email, password) VALUES (%s, %s, %s)', (name, email, password))
            mysql.connection.commit()
            cursor.close()
            flash('You have successfully registered! Please log in.', 'success')
            return redirect(url_for('login'))

    return render_template('signup.html')


# ---------- DASHBOARD ----------
@app.route('/dashboard')
def dashboard():
    if not is_logged_in():
        return redirect(url_for('login'))

    user_id = session['id']
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    # 1. Fetch overall totals for the user
    cur.execute("""
        SELECT 
            COALESCE(SUM(debit), 0) AS total_debit, 
            COALESCE(SUM(credit), 0) AS total_credit
        FROM records 
        WHERE user_id=%s
    """, (user_id,))
    summary = cur.fetchone()
    total_debit = float(summary['total_debit'] or 0)
    total_credit = float(summary['total_credit'] or 0)
    total_balance = total_debit - total_credit

    # 2. Fetch customers (MODIFIED: Included is_paid column)
    cur.execute("""
        SELECT id, name, phone, address, is_paid 
        FROM customers 
        WHERE user_id=%s 
        ORDER BY id DESC
    """, (user_id,))
    customers = cur.fetchall()
    
    # 3. Fetch recent records (limit 20)
    cur.execute("""
        SELECT 
            r.id, 
            DATE_FORMAT(r.date, '%%Y-%%m-%%d') AS date, 
            r.item, 
            r.quantity, 
            r.price, 
            r.debit, 
            r.credit, 
            r.notes, 
            r.balance,
            c.name AS customer_name
        FROM records r
        LEFT JOIN customers c ON r.customer_id = c.id
        WHERE r.user_id=%s
        ORDER BY r.date DESC, r.id DESC
        LIMIT 20
    """, (user_id,))
    records = cur.fetchall()

    cur.close()

    return render_template(
        'dashboard.html',
        name=session['name'],
        records=records,
        total_debit=total_debit,
        total_credit=total_credit,
        total_balance=total_balance,
        customers=customers
    )


# --- NEW LOGIC: MARK CUSTOMER AS PAID (ZEROS BALANCE) ---
@app.route('/customers/<int:customer_id>/mark_paid', methods=['POST'])
def mark_customer_paid(customer_id):
    if not is_logged_in():
        return redirect(url_for('login'))
    
    user_id = session['id']
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)
    
    # 1. Calculate current net balance for the customer
    cur.execute("""
        SELECT COALESCE(SUM(debit), 0) AS total_debit, COALESCE(SUM(credit), 0) AS total_credit
        FROM records WHERE customer_id=%s AND user_id=%s
    """, (customer_id, user_id))
    totals = cur.fetchone()
    
    total_debit = float(totals['total_debit'] or 0)
    total_credit = float(totals['total_credit'] or 0)
    final_balance = total_debit - total_credit

    # Check if a balance is actually owed
    if final_balance > 0.00:
        # 2. Insert a new record to zero out the balance (Credit transaction)
        payment_amount = final_balance
        date = datetime.now().strftime('%Y-%m-%d')
        notes = f"FULL PAYMENT: Balance zeroed out by Rs {payment_amount:.2f}"
        
        # Insert a new record: Debit=0, Credit=payment_amount. The 'balance' column 
        # is just for the record itself (0 - payment_amount)
        cur.execute("""
            INSERT INTO records (user_id, customer_id, date, item, quantity, price, debit, credit, notes, balance)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (user_id, customer_id, date, 'Full Payment Received', 1, 0, 0.00, payment_amount, notes, 0 - payment_amount))
        mysql.connection.commit()
        
        flash(f'Full payment of Rs {payment_amount:.2f} recorded. Balance is now zero.', 'success')
        
    elif final_balance < 0.00:
        flash(f'Customer has a negative balance of Rs {final_balance:.2f}. No payment recorded.', 'warning')
        
    else: # final_balance is 0
          flash('Customer balance is already zero. No payment recorded.', 'info')
        
    # 3. Update the is_paid column to 1 (True) regardless of the balance being > 0 or = 0.
    cur.execute("UPDATE customers SET is_paid = 1 WHERE id = %s AND user_id = %s", (customer_id, user_id))
    mysql.connection.commit()
    cur.close()
    
    return redirect(url_for('customer_detail', customer_id=customer_id))


# ---------- ADD GENERAL RECORD (Not linked to a specific customer) ----------
@app.route('/add_record', methods=['GET', 'POST'])
def add_record():
    if not is_logged_in():
        return redirect(url_for('login'))

    if request.method == 'POST':
        date = request.form.get('date') or datetime.now().strftime('%Y-%m-%d')
        item = request.form.get('item', '')
        quantity = float(request.form.get('quantity') or 0)
        price = float(request.form.get('price') or 0)
        debit = float(request.form.get('debit') or 0)
        credit = float(request.form.get('credit') or 0)
        notes = request.form.get('notes', '')

        balance = debit - credit
        user_id = session['id']

        cursor = mysql.connection.cursor()
        cursor.execute("""
            INSERT INTO records (user_id, customer_id, date, item, quantity, price, debit, credit, notes, balance)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (user_id, None, date, item, quantity, price, debit, credit, notes, balance))
        mysql.connection.commit()
        cursor.close()

        flash('Record added successfully!', 'success')
        return redirect(url_for('dashboard'))

    return render_template('add_record.html')


# ---------- ADD CUSTOMER ----------
@app.route('/add_customer', methods=['GET', 'POST'])
def add_customer():
    if not is_logged_in():
        return redirect(url_for('login'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()
        user_id = session['id']

        if not name:
            flash("Customer name is required.", "danger")
            return redirect(url_for('add_customer'))

        cur = mysql.connection.cursor()
        # NOTE: New customers will default to is_paid=0 based on the SQL schema change.
        cur.execute(
            "INSERT INTO customers (user_id, name, phone, address) VALUES (%s,%s,%s,%s)",
            (user_id, name, phone, address)
        )
        mysql.connection.commit()
        cur.close()
        flash(f"Customer '{name}' added.", "success")
        return redirect(url_for('dashboard'))

    return render_template('add_customer.html')


# ----------------------------------------------------
# -------- CUSTOMER UPDATE & DELETE ROUTES (FIX) -------
# ----------------------------------------------------

# ---------- UPDATE CUSTOMER ----------
@app.route('/customers/<int:customer_id>/update', methods=['GET', 'POST'])
def update_customer(customer_id):
    if not is_logged_in():
        return redirect(url_for('login'))

    user_id = session['id']
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    # 1. Fetch customer details
    cur.execute("SELECT * FROM customers WHERE id=%s AND user_id=%s", (customer_id, user_id))
    customer = cur.fetchone()
    
    if not customer:
        cur.close()
        flash("Customer not found.", "danger")
        return redirect(url_for('dashboard'))

    # 2. Handle POST request (Form Submission)
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()

        if not name:
            flash("Customer name is required.", "danger")
            cur.close()
            return redirect(url_for('update_customer', customer_id=customer_id))

        cur.execute(
            "UPDATE customers SET name = %s, phone = %s, address = %s WHERE id = %s AND user_id = %s",
            (name, phone, address, customer_id, user_id)
        )
        mysql.connection.commit()
        cur.close()
        flash(f"Customer '{name}' updated successfully.", "success")
        return redirect(url_for('customer_detail', customer_id=customer_id))
    
    # 3. Handle GET request (Display Form)
    cur.close()
    return render_template('update_customer.html', customer=customer)


# ---------- DELETE CUSTOMER (POST only) ----------
@app.route('/customers/<int:customer_id>/delete', methods=['POST'])
def delete_customer(customer_id):
    if not is_logged_in():
        return redirect(url_for('login'))

    user_id = session['id']
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    # 1. Fetch customer name before deletion for the flash message
    cur.execute("SELECT name FROM customers WHERE id=%s AND user_id=%s", (customer_id, user_id))
    customer = cur.fetchone()
    
    if not customer:
        cur.close()
        flash("Customer not found.", "danger")
        return redirect(url_for('dashboard'))

    customer_name = customer['name']

    # Use a non-dict cursor for DML operations (DELETE)
    non_dict_cur = mysql.connection.cursor()
    
    # 2. Delete all associated records FIRST (Crucial for database integrity)
    non_dict_cur.execute("DELETE FROM records WHERE customer_id = %s AND user_id = %s", (customer_id, user_id))
    
    # 3. Delete the customer
    non_dict_cur.execute("DELETE FROM customers WHERE id = %s AND user_id = %s", (customer_id, user_id))
    
    mysql.connection.commit()
    non_dict_cur.close()
    
    flash(f"Customer '{customer_name}' and all associated records have been deleted.", "success")
    return redirect(url_for('dashboard'))

# ----------------------------------------------------
# ----------- END CUSTOMER UPDATE & DELETE ROUTES -------
# ----------------------------------------------------


# ---------- CUSTOMER DETAIL + ADD RECORD FOR CUSTOMER ----------
@app.route('/customers/<int:customer_id>', methods=['GET', 'POST'])
def customer_detail(customer_id):
    if not is_logged_in():
        return redirect(url_for('login'))

    user_id = session['id']
    cur = mysql.connection.cursor(MySQLdb.cursors.DictCursor)

    # --- HANDLE POST REQUEST (Adding a new record for this customer) ---
    if request.method == 'POST':
        date = request.form.get('date') or datetime.now().strftime('%Y-%m-%d')
        item = request.form.get('item', '')
        
        try:
            quantity = float(request.form.get('quantity') or 0)
            price = float(request.form.get('price') or 0)
            credit = float(request.form.get('credit') or 0)
            debit = quantity * price
            
        except ValueError:
            flash("Invalid number entered for Quantity, Price, or Credit.", "danger")
            return redirect(url_for('customer_detail', customer_id=customer_id))
            
        notes = request.form.get('notes', '')
        balance = debit - credit 
        
        cur.execute("""
            INSERT INTO records (user_id, customer_id, date, item, quantity, price, debit, credit, notes, balance)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (user_id, customer_id, date, item, quantity, price, debit, credit, notes, balance))
        mysql.connection.commit()
        
        # LOGIC FIX: If a new record is added, the customer's is_paid status should be reset to NOT PAID (0)
        if debit > 0 or credit > 0: # Check if there was any transaction
            cur.execute("UPDATE customers SET is_paid = 0 WHERE id = %s AND user_id = %s", (customer_id, user_id))
            mysql.connection.commit()
            
        flash("Record added for customer.", "success")
        return redirect(url_for('customer_detail', customer_id=customer_id))


    # --- HANDLE GET REQUEST (Displaying customer details and records) ---
    
    # 1. Fetch customer details and verify ownership
    cur.execute("SELECT * FROM customers WHERE id=%s AND user_id=%s", (customer_id, user_id))
    customer = cur.fetchone()
    if not customer:
        cur.close()
        flash("Customer not found.", "danger")
        return redirect(url_for('dashboard'))
    
    # 2. Fetch customer records
    cur.execute("""
        SELECT id, DATE_FORMAT(date, '%%Y-%%m-%%d') AS date, item, quantity, price, debit, credit, notes, balance
        FROM records
        WHERE customer_id=%s AND user_id=%s
        ORDER BY date ASC, id ASC
    """, (customer_id, user_id))
    raw_records = cur.fetchall()
    
    # 3. Calculate running balance in Python
    running_balance = 0
    records = []
    for r in raw_records:
        running_balance += (float(r['debit'] or 0) - float(r['credit'] or 0))
        r['running_balance'] = running_balance
        records.append(r)

    # 4. Totals for this customer
    cur.execute("""
      SELECT COALESCE(SUM(debit), 0) AS total_debit, COALESCE(SUM(credit), 0) AS total_credit
      FROM records WHERE customer_id=%s AND user_id=%s
    """, (customer_id, user_id))
    totals = cur.fetchone()
    cur.close()

    total_debit = float(totals['total_debit'] or 0)
    total_credit = float(totals['total_credit'] or 0)
    final_balance = total_debit - total_credit

    return render_template('customer_detail.html',
                           customer=customer,
                           records=reversed(records),
                           total_debit=total_debit,
                           total_credit=total_credit,
                           balance=final_balance)


# ---------- LOGOUT ----------
@app.route('/logout')
def logout():
    session.pop('loggedin', None)
    session.pop('id', None)
    session.pop('name', None)
    flash('You have been logged out!', 'info')
    return redirect(url_for('login'))


if __name__ == '__main__':
    app.run(debug=True)