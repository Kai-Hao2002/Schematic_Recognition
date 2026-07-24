from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from src.phase2_diff.review_classifier import build_diff_review
def main()->int:
 p=argparse.ArgumentParser(description='Classify an existing hardware graph diff for human review.')
 p.add_argument('--diff',required=True,help='Completed hw_diff_report.json');p.add_argument('--output',required=True,help='Output hardware diff review JSON');a=p.parse_args()
 result=build_diff_review(json.loads(Path(a.diff).read_text(encoding='utf-8')));target=Path(a.output);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8');print(json.dumps({'status':result['status'],'output':str(target),'summary':result['summary']},ensure_ascii=False));return 0
if __name__=='__main__':sys.exit(main())
