from frameflow.services.recap.language import detect_source_language
from frameflow.services.recap.understanding import understand_item

def test_languages():
    assert [detect_source_language(x) for x in ['こんにちは','안녕하세요','你好','Xin chào']] == ['ja','ko','zh','vi']
def test_no_audio_needs_review():
    r=understand_item(object(),'x'); assert r.status=='needs_review' and r.transcript==[]
def test_ocr_only_cues():
    c=[{'start_ms':0,'end_ms':1000,'text':'Xin chào','confidence':.9}]
    r=understand_item(type('C',(),{'cues':c})(),'x'); assert r.language=='vi'
