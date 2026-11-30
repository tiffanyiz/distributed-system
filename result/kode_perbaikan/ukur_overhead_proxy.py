import asyncio, sys, time, json
lport,tport,name=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3]
stat={'c2s':0,'s2c':0,'t':[]}
async def pipe(r,w,key):
    try:
        while True:
            b=await r.read(65536)
            if not b: break
            stat[key]+=len(b); stat['t'].append((time.time(),key,len(b))); w.write(b); await w.drain()
    except Exception: pass
    finally:
        try: w.close()
        except: pass
async def h(cr,cw):
    sr,sw=await asyncio.open_connection('127.0.0.1',tport)
    await asyncio.gather(pipe(cr,sw,'c2s'),pipe(sr,cw,'s2c'))
async def main():
    s=await asyncio.start_server(h,'127.0.0.1',lport)
    async with s:
        while True:
            await asyncio.sleep(1); json.dump(stat['t'],open(f'{name}.json','w'))
asyncio.run(main())
