-- LBM digital: esquema inicial (v2 de la planificacion)
-- Dinero: enteros en colones. Cantidades: enteros en milesimas (qty_milli).
-- Fechas: texto ISO en UTC (AAAA-MM-DDTHH:MM:SSZ).

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT INTO settings(key, value) VALUES
    ('low_stock_default_milli', '3000'),
    ('backup_keep_recent', '30'),
    ('backup_keep_monthly', '12'),
    ('report_recipient', ''),
    ('draft_retention_days', '7');

CREATE TABLE app_security (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    pin_hash        BLOB,
    pin_salt        BLOB,
    kdf_params      TEXT,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_failed_at  TEXT,
    updated_at      TEXT
);
INSERT INTO app_security(id) VALUES (1);

CREATE TABLE products (
    id              INTEGER PRIMARY KEY,
    name            TEXT    NOT NULL CHECK (length(trim(name)) > 0),
    barcode         TEXT    CHECK (barcode IS NULL OR length(barcode) > 0),
    price           INTEGER NOT NULL CHECK (price > 0),
    sell_mode       TEXT    NOT NULL DEFAULT 'unidad' CHECK (sell_mode IN ('unidad', 'medida')),
    unit_label      TEXT,
    stock_milli     INTEGER NOT NULL DEFAULT 0,
    min_stock_milli INTEGER NOT NULL DEFAULT 0 CHECK (min_stock_milli >= 0),
    active          INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    CHECK ((sell_mode = 'unidad' AND unit_label IS NULL)
        OR (sell_mode = 'medida' AND unit_label IS NOT NULL AND length(trim(unit_label)) > 0)),
    CHECK (sell_mode = 'medida' OR (stock_milli % 1000 = 0 AND min_stock_milli % 1000 = 0))
);
CREATE UNIQUE INDEX ux_products_barcode ON products(barcode) WHERE barcode IS NOT NULL;

CREATE TABLE cash_sessions (
    id             INTEGER PRIMARY KEY,
    opened_at      TEXT    NOT NULL,
    opening_amount INTEGER NOT NULL CHECK (opening_amount >= 0),
    status         TEXT    NOT NULL DEFAULT 'abierta' CHECK (status IN ('abierta', 'cerrada')),
    closed_at      TEXT,
    expected_cash  INTEGER,
    counted_cash   INTEGER,
    difference     INTEGER,
    report_snapshot TEXT,
    CHECK (status = 'abierta' OR (closed_at IS NOT NULL AND expected_cash IS NOT NULL
        AND counted_cash IS NOT NULL AND difference IS NOT NULL AND report_snapshot IS NOT NULL))
);
-- Solo puede existir una caja abierta a la vez
CREATE UNIQUE INDEX ux_one_open_session ON cash_sessions(status) WHERE status = 'abierta';

CREATE TRIGGER trg_sessions_closed_no_update BEFORE UPDATE ON cash_sessions
WHEN OLD.status = 'cerrada'
BEGIN SELECT RAISE(ABORT, 'Un cierre de caja ya realizado no se puede modificar.'); END;

CREATE TRIGGER trg_sessions_no_delete BEFORE DELETE ON cash_sessions
BEGIN SELECT RAISE(ABORT, 'Las sesiones de caja no se pueden eliminar.'); END;

CREATE TABLE sales (
    id                   INTEGER PRIMARY KEY,
    number               INTEGER NOT NULL UNIQUE,
    session_id           INTEGER NOT NULL REFERENCES cash_sessions(id),
    created_at           TEXT    NOT NULL,
    total                INTEGER NOT NULL CHECK (total >= 0),
    payment_method       TEXT    NOT NULL CHECK (payment_method IN ('efectivo', 'tarjeta', 'sinpe')),
    cash_received        INTEGER,
    change_given         INTEGER,
    sinpe_name           TEXT,
    status               TEXT    NOT NULL DEFAULT 'completada' CHECK (status IN ('completada', 'anulada')),
    voided_at            TEXT,
    void_reason          TEXT,
    voided_in_session_id INTEGER REFERENCES cash_sessions(id),
    CHECK (payment_method <> 'efectivo' OR (cash_received IS NOT NULL AND change_given IS NOT NULL
        AND cash_received >= total AND change_given = cash_received - total)),
    CHECK (payment_method = 'efectivo' OR (cash_received IS NULL AND change_given IS NULL)),
    CHECK (payment_method <> 'sinpe' OR (sinpe_name IS NOT NULL AND length(trim(sinpe_name)) > 0)),
    CHECK (status = 'completada' OR (voided_at IS NOT NULL AND void_reason IS NOT NULL
        AND length(trim(void_reason)) > 0 AND voided_in_session_id IS NOT NULL))
);
CREATE INDEX ix_sales_session ON sales(session_id);
CREATE INDEX ix_sales_created ON sales(created_at);

CREATE TRIGGER trg_sales_insert_open BEFORE INSERT ON sales
WHEN NEW.status <> 'completada'
  OR COALESCE((SELECT status FROM cash_sessions WHERE id = NEW.session_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'Solo se pueden registrar ventas con la caja abierta.'); END;

CREATE TRIGGER trg_sales_update_rules BEFORE UPDATE ON sales
WHEN NOT (OLD.status = 'completada' AND NEW.status = 'anulada'
    AND NEW.id = OLD.id AND NEW.number = OLD.number AND NEW.session_id = OLD.session_id
    AND NEW.created_at = OLD.created_at AND NEW.total = OLD.total
    AND NEW.payment_method = OLD.payment_method
    AND NEW.cash_received IS OLD.cash_received AND NEW.change_given IS OLD.change_given
    AND NEW.sinpe_name IS OLD.sinpe_name)
BEGIN SELECT RAISE(ABORT, 'Una venta registrada solo puede anularse; no se puede modificar.'); END;

CREATE TRIGGER trg_sales_void_open BEFORE UPDATE ON sales
WHEN NEW.status = 'anulada'
 AND COALESCE((SELECT status FROM cash_sessions WHERE id = NEW.voided_in_session_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'La anulación debe registrarse en la caja abierta.'); END;

CREATE TRIGGER trg_sales_no_delete BEFORE DELETE ON sales
BEGIN SELECT RAISE(ABORT, 'Las ventas no se eliminan; solo se pueden anular.'); END;

CREATE TABLE sale_items (
    id                  INTEGER PRIMARY KEY,
    sale_id             INTEGER NOT NULL REFERENCES sales(id),
    product_id          INTEGER REFERENCES products(id),
    name_snapshot       TEXT    NOT NULL CHECK (length(trim(name_snapshot)) > 0),
    quantity_milli      INTEGER NOT NULL CHECK (quantity_milli > 0),
    unit_label_snapshot TEXT,
    unit_price          INTEGER NOT NULL CHECK (unit_price >= 0),
    subtotal            INTEGER NOT NULL,
    is_manual           INTEGER NOT NULL DEFAULT 0 CHECK (is_manual IN (0, 1)),
    CHECK ((is_manual = 1 AND product_id IS NULL) OR (is_manual = 0 AND product_id IS NOT NULL)),
    CHECK (unit_label_snapshot IS NOT NULL OR quantity_milli % 1000 = 0),
    CHECK (subtotal = (unit_price * quantity_milli + 500) / 1000)
);
CREATE INDEX ix_sale_items_sale ON sale_items(sale_id);
CREATE INDEX ix_sale_items_product ON sale_items(product_id);

CREATE TRIGGER trg_sale_items_insert_open BEFORE INSERT ON sale_items
WHEN COALESCE((SELECT cs.status FROM sales s JOIN cash_sessions cs ON cs.id = s.session_id
               WHERE s.id = NEW.sale_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'No se pueden agregar artículos a una venta de una caja cerrada.'); END;

CREATE TRIGGER trg_sale_items_no_update BEFORE UPDATE ON sale_items
BEGIN SELECT RAISE(ABORT, 'Los artículos de una venta registrada no se pueden modificar.'); END;

CREATE TRIGGER trg_sale_items_no_delete BEFORE DELETE ON sale_items
BEGIN SELECT RAISE(ABORT, 'Los artículos de una venta registrada no se pueden eliminar.'); END;

CREATE TABLE sale_drafts (
    id         INTEGER PRIMARY KEY,
    label      TEXT,
    session_id INTEGER REFERENCES cash_sessions(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE sale_draft_items (
    id                  INTEGER PRIMARY KEY,
    draft_id            INTEGER NOT NULL REFERENCES sale_drafts(id) ON DELETE CASCADE,
    product_id          INTEGER REFERENCES products(id),
    name_snapshot       TEXT    NOT NULL CHECK (length(trim(name_snapshot)) > 0),
    quantity_milli      INTEGER NOT NULL CHECK (quantity_milli > 0),
    unit_price          INTEGER NOT NULL CHECK (unit_price >= 0),
    unit_label_snapshot TEXT,
    is_manual           INTEGER NOT NULL DEFAULT 0 CHECK (is_manual IN (0, 1)),
    CHECK ((is_manual = 1 AND product_id IS NULL) OR (is_manual = 0 AND product_id IS NOT NULL)),
    CHECK (unit_label_snapshot IS NOT NULL OR quantity_milli % 1000 = 0)
);
CREATE INDEX ix_draft_items_draft ON sale_draft_items(draft_id);

CREATE TABLE expenses (
    id             INTEGER PRIMARY KEY,
    session_id     INTEGER NOT NULL REFERENCES cash_sessions(id),
    description    TEXT    NOT NULL CHECK (length(trim(description)) > 0),
    amount         INTEGER NOT NULL CHECK (amount > 0),
    payment_method TEXT    NOT NULL CHECK (payment_method IN ('efectivo', 'tarjeta', 'otro')),
    notes          TEXT,
    created_at     TEXT    NOT NULL
);
CREATE INDEX ix_expenses_session ON expenses(session_id);

CREATE TRIGGER trg_expenses_insert_open BEFORE INSERT ON expenses
WHEN COALESCE((SELECT status FROM cash_sessions WHERE id = NEW.session_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'Solo se pueden registrar gastos con la caja abierta.'); END;

CREATE TRIGGER trg_expenses_update_open BEFORE UPDATE ON expenses
WHEN COALESCE((SELECT status FROM cash_sessions WHERE id = OLD.session_id), '') <> 'abierta'
  OR NEW.session_id <> OLD.session_id
BEGIN SELECT RAISE(ABORT, 'Los gastos de una caja cerrada no se pueden modificar.'); END;

CREATE TRIGGER trg_expenses_delete_open BEFORE DELETE ON expenses
WHEN COALESCE((SELECT status FROM cash_sessions WHERE id = OLD.session_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'Los gastos de una caja cerrada no se pueden eliminar.'); END;

CREATE TABLE cash_movements (
    id              INTEGER PRIMARY KEY,
    session_id      INTEGER NOT NULL REFERENCES cash_sessions(id),
    type            TEXT    NOT NULL CHECK (type IN ('devolucion_venta_anterior', 'devolucion_venta_actual',
                                                      'ajuste_manual_entrada', 'ajuste_manual_salida')),
    amount          INTEGER NOT NULL CHECK (amount > 0),
    affects_cash    INTEGER NOT NULL CHECK (affects_cash IN (0, 1)),
    related_sale_id INTEGER REFERENCES sales(id),
    reason          TEXT    NOT NULL CHECK (length(trim(reason)) > 0),
    created_at      TEXT    NOT NULL,
    -- devolucion_venta_actual es solo informativa (la venta anulada ya no cuenta en los totales)
    CHECK (type <> 'devolucion_venta_actual' OR affects_cash = 0),
    CHECK (type NOT IN ('ajuste_manual_entrada', 'ajuste_manual_salida') OR affects_cash = 1),
    CHECK (type NOT IN ('devolucion_venta_anterior', 'devolucion_venta_actual') OR related_sale_id IS NOT NULL)
);
CREATE INDEX ix_cash_movements_session ON cash_movements(session_id);

CREATE TRIGGER trg_cash_movements_insert_open BEFORE INSERT ON cash_movements
WHEN COALESCE((SELECT status FROM cash_sessions WHERE id = NEW.session_id), '') <> 'abierta'
BEGIN SELECT RAISE(ABORT, 'Los movimientos de caja requieren una caja abierta.'); END;

CREATE TRIGGER trg_cash_movements_no_update BEFORE UPDATE ON cash_movements
BEGIN SELECT RAISE(ABORT, 'Los movimientos de caja no se pueden modificar.'); END;

CREATE TRIGGER trg_cash_movements_no_delete BEFORE DELETE ON cash_movements
BEGIN SELECT RAISE(ABORT, 'Los movimientos de caja no se pueden eliminar.'); END;

CREATE TABLE inventory_movements (
    id          INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL REFERENCES products(id),
    type        TEXT    NOT NULL CHECK (type IN ('inicial', 'venta', 'anulacion', 'ajuste', 'importacion', 'edicion')),
    delta_milli INTEGER NOT NULL,
    sale_id     INTEGER REFERENCES sales(id),
    created_at  TEXT    NOT NULL,
    note        TEXT
);
CREATE INDEX ix_inv_mov_product ON inventory_movements(product_id);

CREATE TABLE backups (
    id          INTEGER PRIMARY KEY,
    filename    TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    reason      TEXT    NOT NULL CHECK (reason IN ('cierre_caja', 'inicio', 'manual', 'pre_restauracion')),
    size_bytes  INTEGER,
    sha256      TEXT,
    verified    INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    usb_copied_at TEXT,
    usb_target  TEXT
);

CREATE TABLE audit_log (
    id        INTEGER PRIMARY KEY,
    at        TEXT NOT NULL,
    action    TEXT NOT NULL,
    entity    TEXT,
    entity_id INTEGER,
    details   TEXT
);
CREATE INDEX ix_audit_at ON audit_log(at);

CREATE TRIGGER trg_audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'El registro de auditoría no se puede modificar.'); END;

CREATE TRIGGER trg_audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'El registro de auditoría no se puede eliminar.'); END;

CREATE TABLE email_outbox (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES cash_sessions(id),
    recipient  TEXT    NOT NULL,
    status     TEXT    NOT NULL DEFAULT 'pendiente' CHECK (status IN ('pendiente', 'enviado', 'error')),
    attempts   INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    pdf_path   TEXT,
    csv_path   TEXT,
    created_at TEXT    NOT NULL,
    sent_at    TEXT
);
