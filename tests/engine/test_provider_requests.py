import pytest
from frameflow.domain.provider import SpendLimit
from frameflow.db.repositories.spend_limits import put_spend_limit
from frameflow.db.repositories.provider_requests import *
from frameflow.domain.time import local_day_start_utc
from frameflow.errors import SpendPriceUnknown,SpendLimitUnset,SpendCapReached,InvalidStateTransition

def setup_limit(app_db,attempt):
 with app_db.transaction() as tx:put_spend_limit(tx,SpendLimit(provider='tts',billing_unit='kchar',unit_price=0.5,daily_cap=10,updated_at=tx.now_iso))

def reserve(app_db,attempt,cost=2):
 with app_db.transaction() as tx:return reserve_provider_request(tx,job_attempt_id=attempt.id,segment_id=None,provider='tts',operation='voice',request_hash='a'*64,idempotency_key=None,reserved_cost=cost)
def test_reservation_refusals_insert_nothing(app_db,attempt):
 with pytest.raises(SpendPriceUnknown),app_db.transaction() as tx:reserve_provider_request(tx,job_attempt_id=attempt.id,segment_id=None,provider='tts',operation='voice',request_hash='a'*64,idempotency_key=None,reserved_cost=None)
 with pytest.raises(SpendLimitUnset):reserve(app_db,attempt)
 assert app_db.connection().execute('SELECT count(*) FROM provider_requests').fetchone()[0]==0

def test_cap_atomic_and_not_sent_releases(app_db,attempt):
 setup_limit(app_db,attempt);a=reserve(app_db,attempt,6)
 with pytest.raises(SpendCapReached):reserve(app_db,attempt,5)
 with app_db.transaction() as tx:mark_provider_request_not_sent(tx,a.id)
 assert spend_usage(app_db.connection(),'tts','2026-12-11T00:00:00.000Z')==0

def test_sent_failure_keeps_reserved_and_transitions(app_db,attempt):
 setup_limit(app_db,attempt);a=reserve(app_db,attempt,4)
 with app_db.transaction() as tx:mark_provider_request_sent(tx,a.id);resolve_provider_request(tx,a.id,status='failed',response_artifact_id=None,response_hash=None)
 assert spend_usage(app_db.connection(),'tts','2026-12-11T00:00:00.000Z')==4
 with pytest.raises(InvalidStateTransition),app_db.transaction() as tx:mark_provider_request_sent(tx,a.id)

def test_startup_recovery(app_db,attempt):
 setup_limit(app_db,attempt);a=reserve(app_db,attempt,2);b=reserve(app_db,attempt,3)
 with app_db.transaction() as tx:mark_provider_request_sent(tx,b.id)
 with app_db.transaction() as tx:r=recover_provider_requests_on_startup(tx)
 assert r.not_sent_ids==[a.id] and r.outcome_unknown_ids==[b.id];assert spend_usage(app_db.connection(),'tts','2026-12-11T00:00:00.000Z')==3

def test_activation_switches_one(app_db):
 from frameflow.db.repositories.tool_installs import insert_tool_install,activate_tool_install,get_active_tool_install
 from frameflow.domain.tools import ToolInstall
 from frameflow.domain.types import new_id
 with app_db.transaction() as tx:
  a=insert_tool_install(tx,ToolInstall(id=new_id(),tool='yt-dlp',version='1',sha256='a'*64,path='tools/a',installed_at=tx.now_iso,is_active=True))
  with pytest.raises(Exception):insert_tool_install(tx,ToolInstall(id=new_id(),tool='yt-dlp',version='2',sha256='b'*64,path='tools/b',installed_at=tx.now_iso,is_active=True))
 with app_db.transaction() as tx:
  b=insert_tool_install(tx,ToolInstall(id=new_id(),tool='yt-dlp',version='2',sha256='b'*64,path='tools/b',installed_at=tx.now_iso,is_active=False));activate_tool_install(tx,'yt-dlp',b.id)
 assert get_active_tool_install(app_db.connection(),'yt-dlp').id==b.id
