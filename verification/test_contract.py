import datetime,json
import pytest,pytz
from dfdatetime import time_elements
from plaso.containers import time_uncertainty as U

def build(parts,precision='1s',zone='Europe/Amsterdam'):
 d=time_elements.TimeElements(time_elements_tuple=parts,precision=precision);d.is_local_time=True
 basis=U.TimeZoneBasis(U.TIME_ZONE_BASIS_NAMED_ZONE,zone,pytz.timezone(zone)) if zone else U.TimeZoneBasis(U.TIME_ZONE_BASIS_UNKNOWN)
 return U.BuildTimeUncertainty(d,'record_time',basis,source_event_data_identifier='event-1',evidence_identifier='file-1',original_time='source literal')
def start(text):return int(datetime.datetime.fromisoformat(text).timestamp()*1000000)
def pairs(u):return [(i.start_timestamp,i.end_timestamp) for i in u.GetIntervals()]
def test_second_precision_overlap():
 u=build((2024,10,27,2,30,0));assert u.status=='ambiguous'
 assert pairs(u)==[(start('2024-10-27T00:30:00+00:00'),start('2024-10-27T00:30:01+00:00')),(start('2024-10-27T01:30:00+00:00'),start('2024-10-27T01:30:01+00:00'))]
def test_gap_unknown():
 u=build((2024,3,31,2,30,0));assert u.status=='unknown' and not u.GetIntervals()
def test_missing_zone_preserves_source():
 u=build((2024,6,1,12,0,0),zone=None);assert u.status=='unknown' and not u.GetIntervals();assert u.original_time=='source literal' and u.source_field=='record_time' and u.evidence_identifier=='file-1'
def test_millisecond_bucket():
 u=build((2024,6,1,12,0,0),'1ms');assert u.GetIntervals()[0].GetDurationMicroseconds()==1000
@pytest.mark.parametrize('month,day,hours',[(3,31,23),(10,27,25),(6,1,24)])
def test_day_precision_follows_local_calendar_day(month,day,hours):
 u=build((2024,month,day,0,0,0),'1d');assert u.GetIntervals()[0].GetDurationMicroseconds()==hours*3600*1000000
@pytest.mark.parametrize('inclusive,expected',[(False,False),(True,True)])
def test_touching_interval_endpoint(inclusive,expected):
 assert U.TimeInterval(0,10,end_inclusive=inclusive).Intersects(U.TimeInterval(10,20)) is expected
def test_roundtrip_retains_union_and_provenance():
 u=build((2024,10,27,2,30,0));assert U.TimeUncertainty.FromDict(json.loads(json.dumps(u.ToDict()))).ToDict()==u.ToDict()
def test_nonoverlapping_events_prove_order():
 a=build((2024,6,1,12,0,0));b=build((2024,6,1,12,0,2));assert a.CompareTo(b)==U.ORDER_RELATION_BEFORE
