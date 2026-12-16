"""One-shot SQLite lifecycle operations and foreground delivery."""
import argparse
import logging
from pathlib import Path
import secrets
import signal
import threading
import time

from server import configured_app, create_app
from . import core, db, mail, maintenance, repairs, uploads


def quarantine(c, *, copied):
    stamp=core.now()
    c.execute("""UPDATE outbox_attempts SET result='uncertain',finished_at=?,error_code='DELIVERY_UNCERTAIN'
                 WHERE finished_at IS NULL AND outbox_id IN (SELECT id FROM outbox WHERE status='sending')""",(stamp,))
    # Restored mail needs a human check against Sent before an explicit retry.
    c.execute("""UPDATE outbox SET status=CASE WHEN status='sending' THEN 'uncertain' ELSE ? END,
                 version=version+1,updated_at=?,next_attempt_at=NULL,lease_token=NULL,lease_expires_at=NULL,
                 last_error_code=CASE WHEN status='sending' OR ? THEN 'DELIVERY_UNCERTAIN' END
                 WHERE status IN ('sending','pending','retry_wait','failed')""",
              ('cancelled' if copied else 'uncertain',stamp,not copied))
    if not copied:
        c.execute("UPDATE revocations SET outcome='held' WHERE encrypted_token IS NOT NULL AND outcome IS NULL")


def after_copy(app):
    if app.config['APP_ENV']=='production':raise RuntimeError('Refusing to scrub production.')
    folder=Path(app.config['DATA_DIR'])
    if not (folder/'clarke.sqlite3').exists():
        if (folder/'secret.key').exists():db.save_key(folder/'secret.key',secrets.token_hex(48).encode())
        return
    db.save_key(folder/'secret.key',secrets.token_hex(48).encode())
    db.load_keys(app)
    with db.connect() as c:
        c.execute('PRAGMA secure_delete=ON')
        c.execute('BEGIN IMMEDIATE')
        quarantine(c,copied=True)
        for table in ('oauth_states','sessions','revocations','idempotency','rate_limits'):
            c.execute(f'DELETE FROM {table}')
        c.execute("""UPDATE integration_secrets SET ciphertext=NULL,state='disconnected',connected_at=NULL,
                     version=version+1,sender_generation=sender_generation+1,last_error_code=NULL""")
        c.execute("""UPDATE settings SET data=json_set(data,'$.emailDeliveryEnabled',json('false')),
                     version=version+1 WHERE id=1""")
        c.execute("UPDATE invitations SET encrypted_token=NULL,revoked_at=COALESCE(revoked_at,?)",(core.now(),))
        c.execute('UPDATE outbox SET body_cipher=NULL')
        c.execute("UPDATE drafts SET receipt_cipher=NULL,token_hash=hex(randomblob(32))")
        # A reference plus contact info can also recover a bearer link.
        for row in c.execute('SELECT id FROM requests'):
            symbols,ref=repairs.new_reference()
            raw=core.token()
            c.execute("""UPDATE requests SET reference_hash=?,reference_cipher=?,
                         status_token_hash=?,status_token_cipher=? WHERE id=?""",
                      (core.digest('reference',symbols),core.encrypt(ref),
                       core.digest('status',raw),core.encrypt(raw),row['id']))
        c.commit()
        c.execute('PRAGMA wal_checkpoint(TRUNCATE)')


def delivery():
    stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:stop.set())
    app=create_app()
    print('Delivery worker ready.',flush=True)
    next_cleanup=0
    # Run synchronously so shutdown waits for the current lease to settle.
    while not stop.is_set():
        with app.app_context():
            try:
                uploads.process_one()
                if not stop.is_set() and time.monotonic()>=next_cleanup:
                    maintenance.reconcile()
                    next_cleanup=time.monotonic()+900
                if app.config['APP_ENV']=='production':
                    if not stop.is_set():mail.drain_one()
                    if not stop.is_set():mail.revoke_one()
            except Exception:
                logging.error('Background work needs review. No sensitive details logged.')
        stop.wait(1)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['migrate','after_copy','after_restore','delivery'])
    action=parser.parse_args().command
    if action=='delivery':return delivery()
    app=configured_app()
    with app.app_context():
        if action=='migrate':db.migrate(app)
        elif action=='after_copy':after_copy(app)
        else:
            with db.transaction() as c:quarantine(c,copied=False)


if __name__=='__main__':main()
