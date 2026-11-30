import datetime,json,pathlib,sys
import pytz
from dfdatetime import time_elements
from plaso.containers import events
from plaso.lib import time_uncertainty as U
from plaso.storage import time_range
from plaso.storage.sqlite import reader,writer
root=pathlib.Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=False);results=[]
for name,parts,query,expected in [('spring',(2024,3,31,0,0,0),'2024-03-31T22:30:00+00:00',0),('autumn',(2024,10,27,0,0,0),'2024-10-27T22:30:00+00:00',1)]:
 dt=time_elements.TimeElements(time_elements_tuple=parts,precision='1d');dt.is_local_time=True
 uncertainty=U.TimeUncertainty.CreateFromDateTime(dt,time_zone=pytz.timezone('Europe/Amsterdam'))
 e=events.EventObject();e.timestamp=uncertainty.GetEarliestTimestamp();e.timestamp_desc='day precision';e.SetTimeUncertainty(uncertainty)
 db=root/(name+'.plaso');w=writer.SQLiteStorageWriter();w.Open(path=str(db));w.AddAttributeContainer(e);w.Close()
 point=int(datetime.datetime.fromisoformat(query).timestamp()*1000000)
 with reader.SQLiteStorageReader(str(db)) as r:actual=len(list(r.GetSortedEvents(time_range=time_range.TimeRange(point,point))))
 results.append({'name':name,'query_utc':query,'expected_matches':expected,'actual_matches':actual,'passed':actual==expected,'stored_intervals':uncertainty.GetTimestampIntervals()})
(root/'results.json').write_text(json.dumps(results,indent=2));print(json.dumps(results));sys.exit(not all(x['passed'] for x in results))
