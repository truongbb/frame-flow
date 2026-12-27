from .recap_worker import RecapWorker
def start_recap_worker_hook(ctx): ctx.recap_worker=RecapWorker(ctx.db,ctx.clock,publisher=ctx.publisher)
def stop_recap_worker_hook(ctx): pass
