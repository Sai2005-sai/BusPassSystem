import sqlite3

conn = sqlite3.connect('buspass.db')
cursor = conn.cursor()

cursor.execute('DROP TABLE IF EXISTS passes')

cursor.execute('''
CREATE TABLE passes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    idproof TEXT NOT NULL,
    email TEXT NOT NULL,
    passtype TEXT NOT NULL,
    photo TEXT NOT NULL,
    status TEXT DEFAULT 'Pending'
)
''')

conn.commit()
conn.close()
print("✅ Database and table created successfully.")
