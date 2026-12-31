import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import jwt
import turso_serverless
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pwdlib import PasswordHash
from pydantic import BaseModel, Field

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALGORITHM = "HS256"
TOKEN_HOURS = int(os.getenv("TOKEN_HOURS", "12"))
password_hash = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)
app = FastAPI(title="Sistem Inventory Multi-Gedung", version="1.0.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def get_db():
    url = os.getenv("TURSO_DATABASE_URL")
    token = os.getenv("TURSO_AUTH_TOKEN")
    if not url or not token:
        raise HTTPException(503, "TURSO_DATABASE_URL dan TURSO_AUTH_TOKEN belum dikonfigurasi")
    return turso_serverless.connect(url, auth_token=token)


def rows(cur):
    names = [d[0] for d in (cur.description or [])]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def one(cur):
    result = rows(cur)
    return result[0] if result else None


def init_db():
    db = get_db()
    try:
        statements = [
            "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, full_name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'staff', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS buildings (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, location TEXT DEFAULT '', notes TEXT DEFAULT '', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)",
            "CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE)",
            "CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, category_id INTEGER, unit TEXT NOT NULL DEFAULT 'pcs', min_stock REAL NOT NULL DEFAULT 0, description TEXT DEFAULT '', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, FOREIGN KEY(category_id) REFERENCES categories(id))",
            "CREATE TABLE IF NOT EXISTS stock_balances (building_id INTEGER NOT NULL, product_id INTEGER NOT NULL, quantity REAL NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, PRIMARY KEY(building_id, product_id), FOREIGN KEY(building_id) REFERENCES buildings(id), FOREIGN KEY(product_id) REFERENCES products(id))",
            "CREATE TABLE IF NOT EXISTS stock_movements (id INTEGER PRIMARY KEY AUTOINCREMENT, movement_no TEXT NOT NULL UNIQUE, movement_type TEXT NOT NULL CHECK(movement_type IN ('IN','OUT','TRANSFER_IN','TRANSFER_OUT','ADJUSTMENT')), building_id INTEGER NOT NULL, destination_building_id INTEGER, product_id INTEGER NOT NULL, quantity REAL NOT NULL CHECK(quantity > 0), reference_no TEXT DEFAULT '', notes TEXT DEFAULT '', created_by INTEGER, created_at TEXT NOT NULL, FOREIGN KEY(building_id) REFERENCES buildings(id), FOREIGN KEY(product_id) REFERENCES products(id), FOREIGN KEY(created_by) REFERENCES users(id))",
            "CREATE INDEX IF NOT EXISTS idx_movements_created ON stock_movements(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_movements_product ON stock_movements(product_id)",
            "CREATE INDEX IF NOT EXISTS idx_movements_building ON stock_movements(building_id)",
        ]
        for sql in statements:
            db.execute(sql)
        db.commit()
        admin_user = os.getenv("ADMIN_USERNAME")
        admin_password = os.getenv("ADMIN_PASSWORD")
        if admin_user and admin_password:
            cur = db.execute("SELECT id FROM users WHERE username = ?", (admin_user,))
            if not cur.fetchone():
                db.execute("INSERT INTO users(username,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?)", (admin_user, password_hash.hash(admin_password), "Administrator", "admin", now()))
                db.commit()
    finally:
        db.close()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def current_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer)):
    if not credentials:
        raise HTTPException(status_code=401, detail="Silakan login terlebih dahulu")
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        db = get_db()
        try:
            cur = db.execute("SELECT id,username,full_name,role,active FROM users WHERE id=?", (payload["sub"],))
            user = one(cur)
        finally:
            db.close()
        if not user or not user["active"]:
            raise HTTPException(status_code=401, detail="Akun tidak aktif")
        return user
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Token tidak valid atau kedaluwarsa")


def admin_only(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Akses khusus administrator")
    return user


class LoginInput(BaseModel):
    username: str
    password: str


class BuildingInput(BaseModel):
    code: str = Field(min_length=1, max_length=30)
    name: str = Field(min_length=1, max_length=120)
    location: str = ""
    notes: str = ""


class ProductInput(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=180)
    category: str = "Umum"
    unit: str = "pcs"
    min_stock: float = Field(default=0, ge=0)
    description: str = ""


class MovementInput(BaseModel):
    movement_type: str
    building_id: int
    product_id: int
    quantity: float = Field(gt=0)
    destination_building_id: Optional[int] = None
    reference_no: str = ""
    notes: str = ""


def next_movement_no(db):
    return "MOV-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2).upper()


@app.on_event("startup")
def startup():
    if not JWT_SECRET:
        # Fail closed: provide a clear startup configuration error rather than a predictable signing key.
        raise RuntimeError("JWT_SECRET wajib diatur di environment variables Vercel")
    init_db()


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    db = get_db()
    try:
        db.execute("SELECT 1").fetchone()
        return {"status": "ok", "database": "connected"}
    finally:
        db.close()


@app.post("/api/auth/login")
def login(data: LoginInput):
    db = get_db()
    try:
        user = one(db.execute("SELECT * FROM users WHERE username=? AND active=1", (data.username,)))
        if not user or not password_hash.verify(data.password, user["password_hash"]):
            raise HTTPException(401, "Username atau password salah")
        token = jwt.encode({"sub": str(user["id"]), "exp": datetime.now(timezone.utc) + timedelta(hours=TOKEN_HOURS)}, JWT_SECRET, algorithm=JWT_ALGORITHM)
        return {"access_token": token, "token_type": "bearer", "user": {"id": user["id"], "username": user["username"], "full_name": user["full_name"], "role": user["role"]}}
    finally:
        db.close()


@app.get("/api/auth/me")
def me(user=Depends(current_user)):
    return user


@app.get("/api/dashboard")
def dashboard(user=Depends(current_user)):
    db = get_db()
    try:
        buildings = one(db.execute("SELECT COUNT(*) AS total FROM buildings WHERE active=1"))["total"]
        products = one(db.execute("SELECT COUNT(*) AS total FROM products WHERE active=1"))["total"]
        stock = one(db.execute("SELECT COALESCE(SUM(quantity),0) AS total FROM stock_balances"))["total"]
        low = one(db.execute("SELECT COUNT(*) AS total FROM (SELECT p.id FROM products p LEFT JOIN stock_balances s ON s.product_id=p.id GROUP BY p.id HAVING COALESCE(SUM(s.quantity),0) <= p.min_stock)"))["total"]
        recent = rows(db.execute("SELECT m.id,m.movement_no,m.movement_type,m.quantity,m.created_at,p.name AS product_name,b.name AS building_name FROM stock_movements m JOIN products p ON p.id=m.product_id JOIN buildings b ON b.id=m.building_id ORDER BY m.id DESC LIMIT 8"))
        return {"buildings": buildings, "products": products, "total_stock": stock, "low_stock": low, "recent": recent}
    finally:
        db.close()


@app.get("/api/buildings")
def list_buildings(user=Depends(current_user)):
    db = get_db()
    try:
        return rows(db.execute("SELECT b.*, COUNT(DISTINCT s.product_id) AS product_count, COALESCE(SUM(s.quantity),0) AS total_stock FROM buildings b LEFT JOIN stock_balances s ON s.building_id=b.id WHERE b.active=1 GROUP BY b.id ORDER BY b.name"))
    finally:
        db.close()


@app.post("/api/buildings")
def create_building(data: BuildingInput, user=Depends(admin_only)):
    db = get_db()
    try:
        db.execute("INSERT INTO buildings(code,name,location,notes,created_at) VALUES(?,?,?,?,?)", (data.code.strip().upper(), data.name.strip(), data.location, data.notes, now()))
        db.commit()
        return {"message": "Gedung berhasil ditambahkan"}
    except Exception as exc:
        db.rollback()
        raise HTTPException(400, f"Gagal menyimpan gedung. Pastikan kode unik. ({exc})")
    finally:
        db.close()


@app.get("/api/products")
def list_products(q: str = "", user=Depends(current_user)):
    db = get_db()
    try:
        return rows(db.execute("SELECT p.*, COALESCE(c.name,'Umum') AS category, COALESCE(SUM(s.quantity),0) AS total_stock FROM products p LEFT JOIN categories c ON c.id=p.category_id LEFT JOIN stock_balances s ON s.product_id=p.id WHERE p.active=1 AND (p.name LIKE ? OR p.code LIKE ?) GROUP BY p.id ORDER BY p.name LIMIT 500", (f"%{q}%", f"%{q}%")))
    finally:
        db.close()


@app.post("/api/products")
def create_product(data: ProductInput, user=Depends(admin_only)):
    db = get_db()
    try:
        db.execute("INSERT OR IGNORE INTO categories(name) VALUES(?)", (data.category.strip() or "Umum",))
        category = one(db.execute("SELECT id FROM categories WHERE name=?", (data.category.strip() or "Umum",)))
        db.execute("INSERT INTO products(code,name,category_id,unit,min_stock,description,created_at) VALUES(?,?,?,?,?,?,?)", (data.code.strip().upper(), data.name.strip(), category["id"], data.unit, data.min_stock, data.description, now()))
        db.commit()
        return {"message": "Barang berhasil ditambahkan"}
    except Exception as exc:
        db.rollback()
        raise HTTPException(400, f"Gagal menyimpan barang. Pastikan kode barang unik. ({exc})")
    finally:
        db.close()


@app.get("/api/stock")
def stock_report(building_id: Optional[int] = None, user=Depends(current_user)):
    db = get_db()
    try:
        sql = "SELECT b.id AS building_id,b.name AS building_name,p.id AS product_id,p.code,p.name AS product_name,p.unit,p.min_stock,COALESCE(s.quantity,0) AS quantity FROM buildings b CROSS JOIN products p LEFT JOIN stock_balances s ON s.building_id=b.id AND s.product_id=p.id WHERE b.active=1 AND p.active=1"
        params = ()
        if building_id:
            sql += " AND b.id=?"
            params = (building_id,)
        sql += " ORDER BY b.name,p.name LIMIT 2000"
        return rows(db.execute(sql, params))
    finally:
        db.close()


@app.post("/api/movements")
def create_movement(data: MovementInput, user=Depends(current_user)):
    kind = data.movement_type.upper()
    if kind not in ("IN", "OUT", "TRANSFER"):
        raise HTTPException(400, "Jenis transaksi harus IN, OUT, atau TRANSFER")
    if kind == "TRANSFER" and (not data.destination_building_id or data.destination_building_id == data.building_id):
        raise HTTPException(400, "Pilih gedung tujuan yang berbeda")
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        src = one(db.execute("SELECT id FROM buildings WHERE id=? AND active=1", (data.building_id,)))
        prod = one(db.execute("SELECT id FROM products WHERE id=? AND active=1", (data.product_id,)))
        if not src or not prod:
            raise HTTPException(404, "Gedung atau barang tidak ditemukan")
        if kind == "TRANSFER":
            dest = one(db.execute("SELECT id FROM buildings WHERE id=? AND active=1", (data.destination_building_id,)))
            if not dest:
                raise HTTPException(404, "Gedung tujuan tidak ditemukan")
        current = one(db.execute("SELECT quantity FROM stock_balances WHERE building_id=? AND product_id=?", (data.building_id, data.product_id)))
        available = float(current["quantity"]) if current else 0.0
        if kind in ("OUT", "TRANSFER") and available < data.quantity:
            raise HTTPException(400, f"Stok tidak mencukupi. Tersedia: {available}")
        movement_no = next_movement_no(db)
        timestamp = now()
        if kind == "IN":
            db.execute("INSERT INTO stock_balances(building_id,product_id,quantity,updated_at) VALUES(?,?,?,?) ON CONFLICT(building_id,product_id) DO UPDATE SET quantity=quantity+excluded.quantity,updated_at=excluded.updated_at", (data.building_id,data.product_id,data.quantity,timestamp))
            db.execute("INSERT INTO stock_movements(movement_no,movement_type,building_id,product_id,quantity,reference_no,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (movement_no,"IN",data.building_id,data.product_id,data.quantity,data.reference_no,data.notes,user["id"],timestamp))
        elif kind == "OUT":
            db.execute("UPDATE stock_balances SET quantity=quantity-?,updated_at=? WHERE building_id=? AND product_id=?", (data.quantity,timestamp,data.building_id,data.product_id))
            db.execute("INSERT INTO stock_movements(movement_no,movement_type,building_id,product_id,quantity,reference_no,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (movement_no,"OUT",data.building_id,data.product_id,data.quantity,data.reference_no,data.notes,user["id"],timestamp))
        else:
            db.execute("UPDATE stock_balances SET quantity=quantity-?,updated_at=? WHERE building_id=? AND product_id=?", (data.quantity,timestamp,data.building_id,data.product_id))
            db.execute("INSERT INTO stock_balances(building_id,product_id,quantity,updated_at) VALUES(?,?,?,?) ON CONFLICT(building_id,product_id) DO UPDATE SET quantity=quantity+excluded.quantity,updated_at=excluded.updated_at", (data.destination_building_id,data.product_id,data.quantity,timestamp))
            db.execute("INSERT INTO stock_movements(movement_no,movement_type,building_id,destination_building_id,product_id,quantity,reference_no,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (movement_no,"TRANSFER_OUT",data.building_id,data.destination_building_id,data.product_id,data.quantity,data.reference_no,data.notes,user["id"],timestamp))
            db.execute("INSERT INTO stock_movements(movement_no,movement_type,building_id,destination_building_id,product_id,quantity,reference_no,notes,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (movement_no+"-IN","TRANSFER_IN",data.destination_building_id,data.building_id,data.product_id,data.quantity,data.reference_no,data.notes,user["id"],timestamp))
        db.commit()
        return {"message": "Transaksi berhasil disimpan", "movement_no": movement_no}
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(400, f"Transaksi gagal: {exc}")
    finally:
        db.close()


@app.get("/api/movements")
def list_movements(user=Depends(current_user)):
    db = get_db()
    try:
        return rows(db.execute("SELECT m.*,p.code,p.name AS product_name,b.name AS building_name,db.name AS destination_name,u.full_name AS created_by_name FROM stock_movements m JOIN products p ON p.id=m.product_id JOIN buildings b ON b.id=m.building_id LEFT JOIN buildings db ON db.id=m.destination_building_id LEFT JOIN users u ON u.id=m.created_by ORDER BY m.id DESC LIMIT 500"))
    finally:
        db.close()
