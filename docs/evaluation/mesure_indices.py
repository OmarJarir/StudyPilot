import os, sys, time, json
ROOT, DEMO = sys.argv[1], sys.argv[2]
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(DEMO, 'eval.db')
from app import create_app
from app.models.learning import DocumentAnalysis
app = create_app(); c = app.test_client()
with c.session_transaction() as s: s['etudiant_id'] = 1
with app.app_context():
    a = DocumentAnalysis.query.filter_by(document_id=2, kind='td').first()
    print('indices stockés exo 3 :', json.dumps(a.data['exercises'][2].get('hints'), ensure_ascii=False)[:300])
for lvl in (1, 2):
    t = time.perf_counter(); r = c.post('/qa/documents/2/hint', json={'exercise': 2, 'level': lvl})
    j = r.get_json(); print(lvl, r.status_code, round(time.perf_counter() - t, 2), 's', len((j.get('hint') or '').split()), 'mots |', (j.get('hint') or j.get('error') or '')[:160])
