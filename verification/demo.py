import datetime,sys
import pytz
from dfdatetime import time_elements
from plaso.containers import time_uncertainty as U
zone=pytz.timezone('Europe/Amsterdam')
def build(parts,precision='1s'):
 d=time_elements.TimeElements(time_elements_tuple=parts,precision=precision);d.is_local_time=True
 return U.BuildTimeUncertainty(d,'record_time',U.TimeZoneBasis(U.TIME_ZONE_BASIS_NAMED_ZONE,zone.zone,zone),original_time=str(parts))
a=build((2024,10,27,2,30,0));assert a.status=='ambiguous' and len(a.GetIntervals())==2
print('Autumn local 02:30:00 has two possible UTC intervals:')
for i in a.GetIntervals():
 print(datetime.datetime.fromtimestamp(i.start_timestamp/1000000,datetime.timezone.utc).isoformat(), 'duration', i.GetDurationMicroseconds(),'us')
b=build((2024,3,31,2,30,0));assert b.status=='unknown' and not b.GetIntervals()
print('Spring local 02:30:00:',b.status,b.unknown_reason)
day=build((2024,3,31,0,0,0),'1d')
expected=(zone.localize(datetime.datetime(2024,4,1))-zone.localize(datetime.datetime(2024,3,31))).total_seconds()/3600
actual=day.GetIntervals()[0].GetDurationMicroseconds()/3600000000
print('Local day on spring transition: expected',expected,'hours')
print('Returned day interval:',actual,'hours')
if actual!=expected:print('Calendar-day precision defect reproduced.')
sys.exit(1 if actual!=expected else 0)
