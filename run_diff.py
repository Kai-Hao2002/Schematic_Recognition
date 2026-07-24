from __future__ import annotations
import argparse,json,sys
from pathlib import Path
from src.phase2_diff.differ import create_hardware_diff
from src.phase2_diff.review_classifier import build_diff_review

def load(path:str)->dict:
    with Path(path).open(encoding='utf-8') as f:return json.load(f)
def main()->int:
    p=argparse.ArgumentParser(description='Deterministically diff two hardware-graph-v2 files.')
    p.add_argument('--baseline',required=True);p.add_argument('--custom',required=True)
    p.add_argument('--baseline-validation',required=True);p.add_argument('--custom-validation',required=True)
    p.add_argument('--output',required=True);p.add_argument('--mapping',required=False,help='Optional board_mapping.json with engineer-confirmed component/net identities.');p.add_argument('--review-output',required=False,help='Optional path to write deterministic net-diff review queue; does not modify the diff result.');a=p.parse_args()
    bv,cv=load(a.baseline_validation),load(a.custom_validation); mapping=load(a.mapping) if a.mapping else None
    blocked=[]
    for label,report in (('baseline',bv),('custom',cv)):
        if report.get('status') == 'failed' or report.get('summary',{}).get('error',0): blocked.append(f'{label} validation failed')
    if blocked: result={'schema':'hardware-graph-diff-v1','status':'blocked','blocked_reasons':blocked}
    else: result=create_hardware_diff(load(a.baseline),load(a.custom),mapping=mapping);result['validation']={'baseline_status':bv.get('status'),'custom_status':cv.get('status')}
    target=Path(a.output);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    
    if a.review_output and result['status'] == 'completed':
        review_target=Path(a.review_output);review_target.parent.mkdir(parents=True,exist_ok=True)
        review_target.write_text(json.dumps(build_diff_review(result),ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    print(json.dumps({'status':result['status'],'output':str(target),'review_output':a.review_output if a.review_output and result['status']=='completed' else None,'summary':result.get('summary')},ensure_ascii=False))
    return 1 if result['status']=='blocked' else 0
if __name__=='__main__':sys.exit(main())
