"""Exercise the shipped lifecycle commands against isolated SQLite data."""
import os
import sqlite3
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

import pytest
from server import create_app

COMMAND=[sys.executable,'-m','clarke.roost']
DATABASE='clarke.sqlite3'


def run(data, action):
    # No application secrets are available during copy.
    env={'PATH':os.environ['PATH'],'DATA_DIR':str(data),'APP_ENV':'sandbox',
         'APP_URL':'https://sandbox.example.test','PYTHONDONTWRITEBYTECODE':'1'}
    subprocess.run(COMMAND+[action],env=env,check=True,timeout=20)


def test_migrate_and_offline_health(tmp_path,monkeypatch):
    monkeypatch.setenv('DATA_DIR',str(tmp_path))
    monkeypatch.setenv('APP_ENV','sandbox')
    monkeypatch.setenv('APP_URL','https://sandbox.example.test/')
    monkeypatch.delenv('PUBLIC_ORIGIN',raising=False)
    monkeypatch.setenv('GIT_SHA','synthetic-revision')
    with pytest.raises(FileNotFoundError):create_app()
    assert not (tmp_path/DATABASE).exists()
    run(tmp_path,'after_copy')
    run(tmp_path,'migrate')
    key=(tmp_path/'secret.key').read_bytes()
    run(tmp_path,'migrate')
    assert (tmp_path/'secret.key').read_bytes()==key
    client=create_app().test_client()
    assert client.get('/health').json=={'status':'ok'}
    assert client.get('/version.json').json['revision']=='synthetic-revision'
    assert 'noindex' in client.get('/health').headers['X-Robots-Tag']
    with sqlite3.connect(tmp_path/DATABASE) as c:c.execute('DROP TABLE outbox')
    assert client.get('/health').status_code==503
    with pytest.raises(sqlite3.OperationalError):create_app()


def test_worker_leaves_nonproduction_mail_alone_and_stops(tmp_path):
    run(tmp_path,'migrate')
    seed_queue(tmp_path)
    env=dict(os.environ,DATA_DIR=str(tmp_path),APP_ENV='dev',DEMO_MODE='false')
    with subprocess.Popen(COMMAND+['delivery'],env=env,stdout=subprocess.PIPE,text=True) as worker:
        try:
            assert worker.stdout.readline().strip()=='Delivery worker ready.'
            with pytest.raises(subprocess.TimeoutExpired):worker.wait(timeout=0.4)
            worker.terminate()
            assert worker.wait(timeout=5)==0
        finally:
            if worker.poll() is None:worker.kill()
    assert states(tmp_path)==['pending','retry_wait','failed','sending']


def states(data):
    with sqlite3.connect(data/DATABASE) as c:
        return [row[0] for row in c.execute('SELECT status FROM outbox ORDER BY rowid LIMIT 4')]


def test_restore_holds_unsent_and_inflight_work(tmp_path):
    run(tmp_path,'migrate')
    seed_queue(tmp_path)
    run(tmp_path,'after_restore')
    run(tmp_path,'after_restore')
    assert states(tmp_path)==['uncertain']*4
    with sqlite3.connect(tmp_path/DATABASE) as c:
        assert c.execute("SELECT outcome FROM revocations").fetchone()==('held',)


def seed_queue(data):
    with sqlite3.connect(data/DATABASE) as c:
        for status in ('pending','retry_wait','failed','sending'):
            c.execute("""INSERT INTO outbox(id,event_key,event_id,kind,recipient_norm,subject,status,
                         sender_generation,created_at,updated_at,next_attempt_at)
                         VALUES(?,?,?,'test','guest@example.test','Test',?,1,unixepoch()*1000,unixepoch()*1000,1)""",(status,)*4)
        c.execute("INSERT INTO revocations VALUES('test','synthetic',0,9999999999999,0,NULL)")


def test_sandbox_copy_invalidates_private_links_and_credentials(app,client,tmp_path):
    from conftest import submit,headers,staff
    from clarke import core,db
    seed_queue(tmp_path)
    receipt,_,_=submit(client)
    bearer={'Authorization':'Bearer '+receipt['statusUrl'].split('#token=')[1]}
    assert client.get('/api/v1/status',headers=bearer).status_code==200
    admin,h,_=staff(app)
    response=admin.post('/api/v1/admin/team/invitations',headers=h,json={'email':'new@example.test','role':'viewer'})
    assert response.status_code==201,response.json
    assert client.post('/api/v1/auth/google/start',headers=headers(client),json={}).status_code==200
    with app.app_context(),db.transaction() as c:
        c.execute("UPDATE integration_secrets SET ciphertext=?,state='connected'",(core.encrypt({'refresh_token':'synthetic'}),))
    encryption=(tmp_path/'encryption.key').read_bytes()
    run(tmp_path,'after_copy')
    run(tmp_path,'migrate')
    assert states(tmp_path)==['cancelled','cancelled','cancelled','uncertain']
    assert (tmp_path/'encryption.key').read_bytes()==encryption
    copied=create_app(dict(app.config,APP_ENV='sandbox',DEMO_MODE=False))
    assert copied.secret_key!=app.secret_key
    guest=copied.test_client()
    assert guest.get('/api/v1/status',headers=bearer).status_code==404
    assert guest.get('/api/v1/bootstrap').json['data']['googleReady'] is False
    assert guest.get('/oauth/callback?state=stale').status_code==503
    with copied.app_context(),db.connect() as c:
        for table in ('sessions','oauth_states','revocations','idempotency'):
            where=' WHERE member_id IS NOT NULL' if table=='sessions' else ''
            assert not c.execute(f'SELECT 1 FROM {table}'+where).fetchone()
        assert not c.execute('SELECT 1 FROM invitations WHERE revoked_at IS NULL OR encrypted_token IS NOT NULL').fetchone()
        assert not c.execute('SELECT 1 FROM integration_secrets WHERE ciphertext IS NOT NULL').fetchone()
        assert not c.execute('SELECT 1 FROM outbox WHERE body_cipher IS NOT NULL').fetchone()
        assert db.settings(c)['emailDeliveryEnabled'] is False
        assert c.execute('SELECT COUNT(*) FROM requests').fetchone()[0]==1


def test_production_alias_and_google_callback(app):
    import uuid
    primary='https://clarke-s-express-shoe-repair.xsolutionsmd.com'
    alias='https://clarkes.xsolutionsmd.com'
    client=create_app(dict(app.config,PUBLIC_ORIGIN=primary)).test_client()
    assert client.get('/admin/login',base_url=alias).location==primary+'/admin/login'
    for origin in (primary,alias):
        token=client.get('/api/v1/bootstrap',base_url=origin).json['data']['csrfToken']
        h={'Origin':origin,'X-CSRF-Token':token,'Idempotency-Key':str(uuid.uuid4())}
        assert client.post('/api/v1/drafts',base_url=origin,headers=h,json={}).status_code==201
    token=client.get('/api/v1/bootstrap',base_url=primary).json['data']['csrfToken']
    response=client.post('/api/v1/auth/google/start',base_url=primary,headers={'Origin':primary,'X-CSRF-Token':token},json={})
    url=response.json['data']['authorizationUrl']
    assert parse_qs(urlparse(url).query)['redirect_uri']==[primary+'/oauth/callback']
