import pandas as pd, numpy as np, glob, json
import sys
R=sys.argv[1].rstrip('/\\')+'/'
q=[50,95,99]
def P(x): return [float(np.percentile(x,k)) for k in q]
out={}
# MQTT 2
d=pd.read_csv(R+'mqtt_sub_log_2laptop.csv'); d['lat']=d.t_recv_ms-d.t_send_ms
dur=(d.t_recv_ms.max()-d.t_recv_ms.min())/1000
out['mqtt2']=dict(n=len(d),sent=int(d.sequence_no.max()),lat=P(d.lat),minlat=int(d.lat.min()),dur=dur,tp=len(d)/dur,loss=1-len(d)/d.sequence_no.max(),
  iqr=[float(np.percentile(d.lat,25)),float(np.percentile(d.lat,75))],payload=d.payload_bytes.mean(),
  lat_after_recovery=P(d[d.sequence_no>=515].lat))
# MQTT 3 main run
def prep(f,drop=None):
    x=pd.read_csv(R+f); 
    if drop: x=x.iloc[drop:]
    x=x.copy(); x['lat']=x.t_recv_ms-x.t_send_ms; x['cl']=x.lat-x.lat.min(); return x
a=prep('mqtt_receiver_laptop2_3laptop.csv',4); b=prep('mqtt_receiver_remote_laptop1_3laptop.csv')
def grp(L,sent):
    allx=pd.concat(L); res=[]
    for x in L:
        dur=(x.t_recv_ms.max()-x.t_recv_ms.min())/1000
        res.append(dict(n=len(x),dur=dur,tp=len(x)/dur,offset=int(x.lat.min()),cl=P(x.cl),seqmin=int(x.sequence_no.min()),seqmax=int(x.sequence_no.max())))
    t0=min(x.t_recv_ms.min() for x in L); t1=max(x.t_recv_ms.max() for x in L); dur=(t1-t0)/1000
    u=set().union(*[set(x.sequence_no) for x in L]); ov=sum(len(set(L[i].sequence_no)&set(L[j].sequence_no)) for i in range(len(L)) for j in range(i+1,len(L)))
    return dict(per=res,union=len(u),overlap=ov,sent=sent,dur=dur,tp_agg=len(allx)/dur,tp_mean=float(np.mean([r['tp'] for r in res])),
      cl=P(allx.cl),cl_iqr=[float(np.percentile(allx.cl,25)),float(np.percentile(allx.cl,75))],loss_union=1-len(u)/sent,payload=float(allx.payload_bytes.mean()))
out['mqtt3']=grp([a,b],max(a.sequence_no.max(),b.sequence_no.max()))
L4=[prep(f) for f in sorted(glob.glob(R+'mqtt_receiver_2026*'))] if False else [prep(f.split('/')[-1]) for f in sorted(glob.glob(R+'mqtt_receiver_2026*'))]
out['mqtt4']=grp(L4,max(x.sequence_no.max() for x in L4))
# REST
def rest(f):
    r=pd.read_csv(R+f); at=r[r.event=='attempt'].reset_index(drop=True); ok=r[r.event=='http_success']; er=r[r.event=='error']
    gap=at.t_send_ms.diff().dropna(); dur=(at.t_send_ms.max()-at.t_send_ms.min())/1000
    return dict(att=len(at),ok=ok.sequence_no.nunique(),err=len(er),dur=dur,tp_att=len(at)/dur,tp_ok=ok.sequence_no.nunique()/dur,
      gap=P(gap),gap_std=float(gap.std()),gt1=float((gap>1010).mean()),gap_max=float(gap.max()),payload=float(at.payload_bytes.mean()),
      iqr=[float(np.percentile(gap,25)),float(np.percentile(gap,75))],gaps=gap.values.tolist())
r2=rest('rest_sender_2laptop.csv'); r3a=rest('rest_sender_sensor01_20261015_145227_151864_3laptop.csv'); r3b=rest('rest_sender_sensor01_20261015_145229_686694_3laptop.csv')
g3=np.array(r3a['gaps']+r3b['gaps'])
out['rest2']={k:v for k,v in r2.items() if k!='gaps'}
out['rest3']=dict(a={k:v for k,v in r3a.items() if k!='gaps'},b={k:v for k,v in r3b.items() if k!='gaps'},gap=P(g3),gap_std=float(g3.std()),gt1=float((g3>1010).mean()),
  att=r3a['att']+r3b['att'],ok=r3a['ok']+r3b['ok'],err=r3a['err']+r3b['err'],tp_att_agg=(r3a['att']+r3b['att'])/299.4,tp_ok_agg=(r3a['ok']+r3b['ok'])/299.4,
  tp_att_mean=(r3a['tp_att']+r3b['tp_att'])/2)
json.dump(out,open("hasil_analisis.json","w"),indent=1,default=float)
print(json.dumps(out,indent=1,default=float))
