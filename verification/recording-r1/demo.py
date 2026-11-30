import json,pathlib,subprocess,sys
mode=sys.argv[1];here=pathlib.Path(__file__).parent;base=pathlib.Path(sys.argv[2]) if len(sys.argv)>2 else here;out=base/(mode+"-run")
cmd=[sys.executable,"-B",str(here/("contract.py" if mode=="parse" else "day_query.py")),str(out)]
if mode=="parse":cmd.append("parse")
q=subprocess.run(cmd,capture_output=True);out.mkdir(parents=True,exist_ok=True);(out/"stdout.log").write_bytes(q.stdout);(out/"stderr.log").write_bytes(q.stderr)
r=json.loads((out/"results.json").read_text())
if mode=="parse":
 rows={x["name"]:x for x in r["results"]}
 print("Real syslog records:",rows["real_syslog_three_records"]["observed"]["count"])
 print("Ambiguous second: two UTC intervals:",rows["real_syslog_overlap"]["passed"])
 print("Nonexistent local time marked unknown:",rows["real_syslog_gap"]["passed"])
 print("Bodyfile UTC fields validated:",rows["real_bodyfile_utc_precision_and_fields"]["passed"])
 print("Result:","PASS" if not r["failed"] else "FAIL")
else:
 for row in r:
  print(row["name"].title()+" query expected matches:",row["expected_matches"])
  print(row["name"].title()+" query actual matches:",row["actual_matches"])
 print("Result:","PASS" if all(x["passed"] for x in r) else "FAIL")
raise SystemExit(q.returncode)
