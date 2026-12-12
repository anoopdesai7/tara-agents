import sqlite3, random, time, json, hashlib
FIELDS = ('id','item','kind','qty','unit','region','day','flag','version')
SCHEMA = 'events(id,item,kind,qty,unit,region,day,flag,version)'; DOMAIN = {'item':(0,3),'kind':(0,1),'qty':(0,5),'unit':(1,9),'region':(0,2),'day':(0,5),'flag':(0,1),'version':(0,2)}
def dump(x): return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'))
def hash_obj(x): return hashlib.sha256(dump(x).encode()).hexdigest()
def latest(rows):
    out={}
    for r in rows:
        if r['item'] not in out or (r['version'],r['id'])>(out[r['item']]['version'],out[r['item']]['id']): out[r['item']]=r
    return list(out.values())

def oracle(name, rows, alternate=False):
    if name=='weighted': return sum(r['qty']*r['unit'] for r in rows if r['flag']==0 and r['day'] >= (3 if alternate else 2) and r['region']!=2)
    if name=='distinct': return len({r['item'] for r in rows if r['kind']==1 and r['qty'] >= (3 if alternate else 2) and r['flag']==0})
    if name=='balance': return sum((1 if r['kind']==0 else -1)*r['qty'] for r in rows if r['flag']==0 and r['day'] <= (3 if alternate else 4))
    if name=='latest': return sum(r['qty']*r['unit'] for r in latest(rows) if r['flag']==0 and r['region']!= (1 if alternate else 2))
    if name=='qualified': return sum(1 for g in range(4) if sum(r['qty'] for r in rows if r['item']==g and r['flag']==0 and r['kind']==1)>= (5 if alternate else 4) and any(r['item']==g and r['flag']==0 and r['kind']==0 for r in rows))
    if name=='peak': return max([0]+[sum(r['qty']*r['unit'] for r in rows if r['region']==g and r['flag']==0 and r['day'] >= (3 if alternate else 2)) for g in range(3)])
    if name=='paired': return sum(1 for g in range(4) if any(a['item']==g and a['flag']==0 and a['kind']==0 and any(b['item']==g and b['flag']==0 and b['kind']==1 and (b['day']>=a['day'] if alternate else b['day']>a['day']) for b in rows) for a in rows))
    if name=='capped': return sum(min(8 if alternate else 7,max(0,sum((1 if r['kind']==0 else -1)*r['qty'] for r in rows if r['item']==g and r['flag']==0))) for g in range(4))
    raise KeyError(name)

SQL_SPECS = {
'weighted': ('Sum qty*unit for unflagged rows, day >= 2, region not 2.','Sum qty*unit for unflagged rows, day >= 3, region not 2.', 'SELECT COALESCE(SUM(qty*unit),0) FROM events WHERE flag=0 AND day>=2 AND region<>2','SELECT COALESCE(SUM(qty*unit),0) FROM events WHERE flag=0 AND day>=3 AND region<>2'),
'distinct': ('Count distinct items with an unflagged kind=1 row with qty >= 2.','Count distinct items with an unflagged kind=1 row with qty >= 3.','SELECT COUNT(DISTINCT item) FROM events WHERE flag=0 AND kind=1 AND qty>=2','SELECT COUNT(DISTINCT item) FROM events WHERE flag=0 AND kind=1 AND qty>=3'),
'balance': ('Sum qty for kind=0 minus qty for kind=1, over unflagged rows with day <= 4.','Sum qty for kind=0 minus qty for kind=1, over unflagged rows with day <= 3.','SELECT COALESCE(SUM(CASE WHEN kind=0 THEN qty ELSE -qty END),0) FROM events WHERE flag=0 AND day<=4','SELECT COALESCE(SUM(CASE WHEN kind=0 THEN qty ELSE -qty END),0) FROM events WHERE flag=0 AND day<=3'),
'latest': ('For each item select the row with greatest version, breaking ties by greatest id. Only after selecting latest rows, sum qty*unit over unflagged rows outside region 2.','For each item select the row with greatest version, breaking ties by greatest id. Only after selecting latest rows, sum qty*unit over unflagged rows outside region 1.','WITH ranked AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY item ORDER BY version DESC,id DESC) AS rn FROM events) SELECT COALESCE(SUM(qty*unit),0) FROM ranked WHERE rn=1 AND flag=0 AND region<>2','WITH ranked AS (SELECT *,ROW_NUMBER() OVER(PARTITION BY item ORDER BY version DESC,id DESC) AS rn FROM events) SELECT COALESCE(SUM(qty*unit),0) FROM ranked WHERE rn=1 AND flag=0 AND region<>1'),
'qualified': ('Count items whose unflagged kind=1 rows have total qty >= 4 AND have at least one unflagged kind=0 row.','Count items whose unflagged kind=1 rows have total qty >= 5 AND have at least one unflagged kind=0 row.','SELECT COUNT(*) FROM (SELECT item FROM events WHERE flag=0 GROUP BY item HAVING SUM(CASE WHEN kind=1 THEN qty ELSE 0 END)>=4 AND SUM(CASE WHEN kind=0 THEN 1 ELSE 0 END)>0)','SELECT COUNT(*) FROM (SELECT item FROM events WHERE flag=0 GROUP BY item HAVING SUM(CASE WHEN kind=1 THEN qty ELSE 0 END)>=5 AND SUM(CASE WHEN kind=0 THEN 1 ELSE 0 END)>0)'),
'peak': ('For each region sum qty*unit over unflagged rows with day >= 2. Return the largest regional sum, or zero if no qualifying rows.','For each region sum qty*unit over unflagged rows with day >= 3. Return the largest regional sum, or zero if no qualifying rows.','SELECT COALESCE(MAX(total),0) FROM (SELECT region,SUM(qty*unit) AS total FROM events WHERE flag=0 AND day>=2 GROUP BY region)','SELECT COALESCE(MAX(total),0) FROM (SELECT region,SUM(qty*unit) AS total FROM events WHERE flag=0 AND day>=3 GROUP BY region)'),
'paired': ('Count distinct items with an unflagged kind=0 row and an unflagged kind=1 row on a strictly later day. Count each item once.','Count distinct items with an unflagged kind=0 row and an unflagged kind=1 row on the same or a later day. Count each item once.','SELECT COUNT(DISTINCT a.item) FROM events a JOIN events b ON a.item=b.item WHERE a.flag=0 AND b.flag=0 AND a.kind=0 AND b.kind=1 AND b.day>a.day','SELECT COUNT(DISTINCT a.item) FROM events a JOIN events b ON a.item=b.item WHERE a.flag=0 AND b.flag=0 AND a.kind=0 AND b.kind=1 AND b.day>=a.day'),
'capped': ('For each item compute signed net qty over unflagged rows (kind=0 positive, kind=1 negative), clamp each item net separately to [0,7], then sum the clamped nets.','For each item compute signed net qty over unflagged rows (kind=0 positive, kind=1 negative), clamp each item net separately to [0,8], then sum the clamped nets.','SELECT COALESCE(SUM(MIN(7,MAX(0,net))),0) FROM (SELECT item,SUM(CASE WHEN kind=0 THEN qty ELSE -qty END) AS net FROM events WHERE flag=0 GROUP BY item)','SELECT COALESCE(SUM(MIN(8,MAX(0,net))),0) FROM (SELECT item,SUM(CASE WHEN kind=0 THEN qty ELSE -qty END) AS net FROM events WHERE flag=0 GROUP BY item)')}
SQL_DEV = ['weighted','distinct','balance']; SQL_EVAL = ['latest','qualified','peak','paired','capped']
SCHEMA_TEXT = (SCHEMA+'; all columns are integers; id unique 0..31; '+', '.join(f'{k}={a}..{b}' for k,(a,b) in DOMAIN.items())+'. Inputs are lists of at most 12 rows, possibly empty. Return a single integer scalar; empty aggregates are zero. Use only read-only SQLite SELECT/CTE queries.')

def row(i, **kw):
    r=dict(id=i,item=0,kind=0,qty=2,unit=3,region=0,day=2,flag=0,version=0); r.update(kw); return r
BOUNDARIES=[[],[row(0)], [row(0,kind=1)], [row(0,day=4)], [row(0,region=1)], [row(0,region=2)], [row(0,kind=0,qty=1),row(1,kind=1,qty=4)], [row(0,kind=0),row(1,kind=1)], [row(0,qty=4),row(1,qty=4)], [row(0,version=1,qty=5),row(1,version=1,flag=1)], [row(0,qty=5,item=0),row(1,qty=5,item=1),row(2,kind=1,qty=5,item=0)]]
def random_rows(rng):
    return [dict(id=i,**{k:rng.randint(a,b) for k,(a,b) in DOMAIN.items()}) for i in range(rng.randint(1,12))]
def private_suite(name):
    rng=random.Random(20261211+int(hash_obj(name)[:8],16)); return BOUNDARIES+[random_rows(rng) for _ in range(40)]
def validate_rows(rows):
    if not isinstance(rows,list) or len(rows)>12: raise ValueError('expected list of at most 12 rows')
    ids=[]
    for r in rows:
        if not isinstance(r,dict) or set(r)!=set(FIELDS) or any(type(v) is not int for v in r.values()): raise ValueError('record schema mismatch')
        if not 0<=r['id']<=31 or any(not a<=r[k]<=b for k,(a,b) in DOMAIN.items()): raise ValueError('out-of-range record')
        ids.append(r['id'])
    if len(ids)!=len(set(ids)): raise ValueError('duplicate id')
    return rows
ALLOWED_FN={'sum','count','min','max','coalesce','ifnull','nullif','abs','round','row_number','rank','dense_rank','lag','lead','total','avg','iif'}
def run_sql(sql, rows):
    validate_rows(rows)
    if not isinstance(sql,str) or len(sql)>5000 or not sql.lstrip().lower().startswith(('select','with')): return {'status':'error','error':'invalid read-only query'}
    con=sqlite3.connect(':memory:'); start=time.monotonic(); steps=[0]
    try:
        con.execute('CREATE TABLE events ('+','.join(f'{k} INTEGER' for k in FIELDS)+')')
        con.executemany('INSERT INTO events VALUES ('+','.join('?' for _ in FIELDS)+')',[tuple(r[k] for k in FIELDS) for r in rows]); con.commit()
        con.execute('PRAGMA query_only=ON')
        if hasattr(con,'setlimit'):
            for attr,lim in [('SQLITE_LIMIT_LENGTH',100000),('SQLITE_LIMIT_SQL_LENGTH',5000),('SQLITE_LIMIT_COLUMN',40),('SQLITE_LIMIT_EXPR_DEPTH',80),('SQLITE_LIMIT_COMPOUND_SELECT',8),('SQLITE_LIMIT_ATTACHED',0)]:
                con.setlimit(getattr(sqlite3,attr),lim)
        def auth(action,a,b,db,trigger):
            if action==sqlite3.SQLITE_SELECT: return sqlite3.SQLITE_OK
            if action==sqlite3.SQLITE_READ and a=='events' and db=='main': return sqlite3.SQLITE_OK
            if action==sqlite3.SQLITE_FUNCTION and (b or '').lower() in ALLOWED_FN: return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        def progress():
            steps[0]+=100; return int(steps[0]>100000 or time.monotonic()-start>0.25)
        con.set_authorizer(auth);con.set_progress_handler(progress,100)
        values=con.execute(sql).fetchmany(2)
        if len(values)!=1 or len(values[0])!=1 or type(values[0][0]) is not int: return {'status':'error','error':'expected one integer scalar'}
        return {'status':'ok','actual':values[0][0]}
    except (sqlite3.Error,ValueError) as e: return {'status':'error','error':str(e)[:200]}
    finally: con.close()

def make_sql_tasks(counts, seed="tara-v06-20261211"):
    tasks = []
    for split, names in (("dev", SQL_DEV), ("eval", SQL_EVAL)):
        selected = sorted(names, key=lambda n: hash_obj([seed, n]))[:counts[split]]
        if len(selected) != counts[split]:
            raise ValueError("This SQL suite has 3 development and 5 held-out families")
        for name in selected:
            # Two public examples; all boundary/property cases remain held out.
            public_rows = [[], [row(0, day=5, qty=1)]]
            pub = [{"test_id": "public_" + str(i), "rows": rows,
                    "expected": oracle(name, rows)} for i, rows in enumerate(public_rows)]
            private_rows = private_suite(name)
            public_hashes = {hash_obj(x) for x in public_rows}
            private = [{"test_id": "hidden_" + str(i), "rows": rows,
                        "expected": oracle(name, rows)} for i, rows in enumerate(private_rows)
                       if hash_obj(rows) not in public_hashes]
            good, faulty = SQL_SPECS[name][2:4]
            assert all(run_sql(good, t["rows"]).get("actual") == t["expected"] for t in pub + private)
            assert any(run_sql(faulty, t["rows"]).get("actual") != t["expected"] for t in private)
            tasks.append({"id": "sql:" + name, "source": "custom_sql_v06", "stratum": "sql",
                          "split": split, "kind": "sql", "spec": SCHEMA_TEXT + "\n" + SQL_SPECS[name][0],
                          "reference_code": good, "seeded_candidate": faulty,
                          "public_tests": pub, "private_tests": private,
                          "metadata": {"family": name, "revision": "sda8-v06-20261211",
                                       "oracle": "independent_python", "source_hash": hash_obj(SQL_SPECS[name]),
                                       "selection_is_model_outcome_independent": True}})
    return tasks
