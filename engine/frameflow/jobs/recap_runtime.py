from __future__ import annotations
import threading
from .recap_worker import RecapWorker

def start_recap_worker_hook(ctx):
    if getattr(ctx,'recap_worker',None): return
    worker=RecapWorker(ctx.db,ctx.clock,publisher=ctx.publisher,app=ctx,work_dir=ctx.settings.app_data_dir); ctx.recap_worker=worker
    stop=threading.Event(); ctx.recap_worker_stop=stop
    def loop():
        while not stop.is_set():
            if not worker.run_once(): stop.wait(.2)
    t=threading.Thread(target=loop,name='frameflow-recap-worker',daemon=True); ctx.recap_worker_thread=t; t.start()

def stop_recap_worker_hook(ctx):
    worker=getattr(ctx,'recap_worker',None)
    if worker: worker.stop()
    stop=getattr(ctx,'recap_worker_stop',None)
    if stop: stop.set()
    t=getattr(ctx,'recap_worker_thread',None)
    if t: t.join(timeout=5)
    ctx.recap_worker_thread=None
    ctx.recap_worker=None
