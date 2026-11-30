"""Independent interval checks using real local parser/storage paths."""
import datetime,json,os,pathlib,sys
import pytz
import plaso
from dfdatetime import time_elements
from dfvfs.lib import definitions
from dfvfs.path import factory
from dfvfs.resolver import resolver
from plaso.containers import artifacts,events
from plaso.engine import timeliner
from plaso.lib import time_uncertainty as U
from plaso.parsers import bodyfile,mediator
from plaso.parsers.text_plugins import syslog
from plaso.storage import time_range
from plaso.storage.sqlite import reader,writer
ROOT=pathlib.Path(sys.argv[1]);ROOT.mkdir(parents=True,exist_ok=True)
DATA=pathlib.Path(plaso.__file__).parent/'data';results=[]
def case(name,fn):
 if len(sys.argv)>2 and sys.argv[2]=='parse' and name.startswith('day_precision_'):return
 try:
  good,observed=fn();results.append({'name':name,'passed':good,'observed':observed})
 except Exception as e:results.append({'name':name,'passed':False,'fixture_error':type(e).__name__+': '+str(e)})
def uncertainty(parts,precision='1s',zone='Europe/Amsterdam'):
 dt=time_elements.TimeElements(time_elements_tuple=parts,precision=precision);dt.is_local_time=True
 return U.TimeUncertainty.CreateFromDateTime(dt,time_zone=pytz.timezone(zone) if zone else None)
def utc(text):return int(datetime.datetime.fromisoformat(text).timestamp()*1000000)
def precision_day(month,day):
 dt=datetime.datetime(2024,month,day);tz=pytz.timezone('Europe/Amsterdam');end=dt+datetime.timedelta(days=1)
 expected=[(int(tz.localize(dt).timestamp()*1000000),int(tz.localize(end).timestamp()*1000000)-1)]
 actual=uncertainty((2024,month,day,0,0,0),'1d').GetTimestampIntervals()
 return actual==expected,{'expected_intervals':expected,'actual_intervals':actual,'expected_hours':(expected[0][1]-expected[0][0]+1)/3600000000,'actual_hours':(actual[0][1]-actual[0][0]+1)/3600000000}
def seconds():
 a=uncertainty((2024,10,27,2,30,0));expected=[(utc('2024-10-27T00:30:00+00:00'),utc('2024-10-27T00:30:01+00:00')-1),(utc('2024-10-27T01:30:00+00:00'),utc('2024-10-27T01:30:01+00:00')-1)]
 return a.GetTimestampIntervals()==expected,{'actual':a.GetTimestampIntervals(),'expected':expected}
def unknown():
 a=uncertainty((2024,6,1,12,0,0),zone=None);return a.is_unknown and not a.GetTimestampIntervals(),a.CopyToDict()
def gap():
 a=uncertainty((2024,3,31,2,30,0));return a.is_unknown and not a.GetTimestampIntervals() and a.status=='nonexistent',a.CopyToDict()
def exact_precision():
 a=uncertainty((2024,6,1,12,0,0),'1ms');interval=a.GetTimestampIntervals();return interval==[(utc('2024-06-01T10:00:00+00:00'),utc('2024-06-01T10:00:00+00:00')+999)],interval
def parse(name,text,kind='syslog',zone='Europe/Amsterdam'):
 root=ROOT/name;root.mkdir();path=root/'evidence.txt';path.write_text(text);os.utime(path,(1704067200,1704067200));db=root/'events.plaso'
 spec=factory.Factory.NewPathSpec(definitions.TYPE_INDICATOR_OS,location=str(path));store=writer.SQLiteStorageWriter();store.Open(path=str(db));m=mediator.ParserMediator();m.SetStorageWriter(store);entry=resolver.Resolver.OpenFileEntry(spec);m.SetFileEntry(entry);stream=events.EventDataStream();stream.path_spec=entry.path_spec;m.ProduceEventDataStream(stream);file=entry.GetFileObject()
 parser=syslog.TraditionalSyslogTextPlugin() if kind=='syslog' else bodyfile.BodyfileParser()
 try:
  if kind=='syslog':parser.UpdateChainAndProcess(m,file_object=file)
  else:parser.Parse(m,file)
 finally:file.close()
 configs=[]
 if zone:
  c=artifacts.SystemConfigurationArtifact(time_zone=zone);c.path_specs=[spec];configs=[c]
 t=timeliner.EventDataTimeliner(data_location=str(DATA),preferred_year=2024,system_configurations=configs)
 for event in list(store.GetAttributeContainers('event_data')):t.ProcessEventData(store,event,stream)
 store.Close()
 with reader.SQLiteStorageReader(str(db)) as r:
  items=list(r.GetSortedEvents());pairs=[(x,r.GetAttributeContainerByIdentifier(events.EventData.CONTAINER_TYPE,x.GetEventDataIdentifier())) for x in items]
 return db,pairs
if len(sys.argv)>2 and sys.argv[2]=='host':
 db,pairs=parse('host','Oct 27 02:30:00 host app[1]: repeated\n')
 print(json.dumps([{'intervals':e.GetTimestampIntervals(),'status':e.time_uncertainty.status,'zone':e.timestamp_time_zone} for e,_ in pairs],sort_keys=True));sys.exit(0)
case('day_precision_spring_transition',lambda:precision_day(3,31))
case('day_precision_autumn_transition',lambda:precision_day(10,27))
case('day_precision_ordinary_day',lambda:precision_day(6,1))
case('second_precision_ambiguous_time',seconds)
case('unknown_timezone_stays_unknown',unknown)
case('nonexistent_time_has_no_instant',gap)
case('millisecond_width',exact_precision)
db,pairs=parse('syslog','Mar 31 02:30:00 host app[1]: gap\nJun  1 12:00:00 host app[1]: normal\nOct 27 02:30:00 host app[1]: overlap\n')
by_message={d.message_body:e for e,d in pairs}
case('real_syslog_three_records',lambda:(len(pairs)==3,{'count':len(pairs)}))
case('real_syslog_overlap',lambda:(by_message['overlap'].GetTimestampIntervals()==[(1729989000000000,1729989000999999),(1729992600000000,1729992600999999)],by_message['overlap'].GetTimestampIntervals()))
case('real_syslog_gap',lambda:(by_message['gap'].IsTimeUnknown(),{'status':by_message['gap'].time_uncertainty.status}))
case('storage_preserves_evidence_identifier',lambda:(all(e.time_uncertainty.event_data_identifier==e.GetEventDataIdentifier().CopyToString() for e,_ in pairs),[e.time_uncertainty.event_data_identifier for e,_ in pairs]))
def queries():
 with reader.SQLiteStorageReader(str(db)) as r:
  first=list(r.GetSortedEvents(time_range=time_range.TimeRange(1729989000999999,1729989000999999)))
  between=list(r.GetSortedEvents(time_range=time_range.TimeRange(1729990800000000,1729990800000000)))
  second=list(r.GetSortedEvents(time_range=time_range.TimeRange(1729992600000000,1729992600000000)))
 return len(first)==1 and not between and len(second)==1,{'inclusive_last_microsecond':len(first),'between_disjoint_intervals':len(between),'second_interval_first_microsecond':len(second)}
case('sqlite_queries_union_and_closed_endpoints',queries)
def repeated():
 with reader.SQLiteStorageReader(str(db)) as r:
  first=[e.GetEventDataIdentifier().CopyToString() for e in r.GetSortedEvents()];second=[e.GetEventDataIdentifier().CopyToString() for e in r.GetSortedEvents()]
 return first==second,first
case('repeated_storage_sort_is_stable',repeated)
_,up=parse('unknown','Oct 27 02:30:00 host app[1]: nozone\n',zone=None)
case('real_syslog_unknown_zone',lambda:(len(up)==1 and up[0][0].IsTimeUnknown(),{'count':len(up),'unknown':up[0][0].IsTimeUnknown()}))
_,bp=parse('bodyfile','0|/example|1|r/rrw-------|0|0|10|1729989000|1729989001|1729989002|0\n',kind='body',zone=None)
case('real_bodyfile_utc_precision_and_fields',lambda:(len(bp)==3 and {e.timestamp_source for e,_ in bp}=={'access_time','modification_time','change_time'} and all(e.timestamp_time_zone=='UTC' and e.GetTimestampIntervals()==[(e.timestamp,e.timestamp+999999)] for e,_ in bp),[{'source':e.timestamp_source,'intervals':e.GetTimestampIntervals(),'zone':e.timestamp_time_zone} for e,_ in bp]))
_,other=parse('other-evidence','Oct 27 02:30:00 host app[1]: overlap\n')
case('dedup_distinguishes_evidence_files',lambda:(U.GetEventDeduplicationKey(by_message['overlap'],next(d for e,d in pairs if e is by_message['overlap']))!=U.GetEventDeduplicationKey(*other[0]),{'different_paths':True}))
def legacy():
 e=events.EventObject();e.timestamp=12345;return e.GetTimestampIntervals()==[(12345,12345)],e.GetTimestampIntervals()
case('old_exact_event_stays_exact',legacy)
report={'source':str(pathlib.Path(plaso.__file__).resolve()),'results':results,'passed':sum(x['passed'] for x in results),'failed':sum(not x['passed'] for x in results),'scope':'Real temporary syslog/bodyfile inputs, SQLite storage and range queries; independent pytz local-day boundaries; no user evidence collected.'}
(ROOT/'results.json').write_text(json.dumps(report,indent=2));print(json.dumps({'passed':report['passed'],'failed':[x['name'] for x in results if not x['passed']]}));sys.exit(bool(report['failed']))
