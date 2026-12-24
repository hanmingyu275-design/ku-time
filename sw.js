// 출발 알림: 신호가 오면 폰에 저장해 둔 문구를 띄우고, 다음 주 알림을 이어서 예약한다
const API='https://ku-time.vercel.app/api/alert',WEEK=6.9*86400,now=()=>Date.now()/1000;
const box=()=>caches.open('ku-alarm');
const read=async()=>{const r=await (await box()).match('state');return r?r.json():{items:[],ids:{}}};
const write=async s=>(await box()).put('state',new Response(JSON.stringify(s)));
let turn=Promise.resolve();
const alone=f=>turn=turn.then(f,f);
async function ask(body){
 const sub=await registration.pushManager.getSubscription();if(!sub)throw Error('off');
 const r=await fetch(API,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({endpoint:sub.endpoint,...body})});
 if(!r.ok)throw Error('server '+r.status);
 return (await r.json()).ids;
}
// 바뀐 시각은 취소하고 새 시각만 예약한다. 서버는 한 번에 8개까지 받는다
async function book(s){
 const t=now(),want=s.items.map(x=>x.at).filter(at=>at>t+5&&at<t+WEEK),drop=Object.keys(s.ids).filter(at=>+at>t&&!want.includes(+at)),times=want.filter(at=>!s.ids[at]).slice(0,8);
 if(times.length||drop.length)Object.assign(s.ids,await ask({times,cancel:drop.map(at=>s.ids[at])}));
 for(const at of Object.keys(s.ids))if(drop.includes(at)||+at<t-3600)delete s.ids[at];
 await write(s);
}
// 지하철에서 인터넷이 끊겨도 열리게, 화면은 새것을 먼저 받고 안 되면 저장해 둔 것을 쓴다
const PAGE='ku-page';
addEventListener('install',e=>{skipWaiting();e.waitUntil(caches.open(PAGE).then(c=>c.add('./')).catch(()=>{}))});
addEventListener('fetch',e=>{
 const u=new URL(e.request.url);
 if(e.request.method!=='GET')return;
 if(e.request.mode==='navigate'&&u.origin===location.origin)e.respondWith((async()=>{
  const c=await caches.open(PAGE),old=()=>c.match('./');
  const fresh=fetch(e.request).then(async r=>{if(r.ok)await c.put('./',r.clone());return r});
  fresh.catch(()=>{});
  try{return await Promise.race([fresh,new Promise((_,no)=>setTimeout(no,5000))])}catch{return await old()||fresh}
 })());
 else if(/^(fonts\.(googleapis|gstatic)\.com|cdn\.jsdelivr\.net)$/.test(u.hostname))e.respondWith((async()=>{
  const c=await caches.open(PAGE),hit=await c.match(e.request);if(hit)return hit;
  const r=await fetch(e.request);if(r.ok||r.type==='opaque')await c.put(e.request,r.clone());return r;
 })());
});
addEventListener('activate',e=>e.waitUntil(clients.claim()));
addEventListener('message',e=>e.waitUntil(alone(async()=>{
 let ok=true;
 try{
  const s=await read();
  if(e.data.type==='set'){s.items=e.data.items;await book(s)}
  if(e.data.type==='off'){s.items=[];try{await book(s)}finally{await write({items:[],ids:{}})}}
 }catch{ok=false}
 e.ports[0]?.postMessage(ok);
})));
addEventListener('push',e=>e.waitUntil(alone(async()=>{
 const s=await read(),t=now(),near=s.items.filter(x=>Math.abs(x.at-t)<1200).sort((a,b)=>Math.abs(a.at-t)-Math.abs(b.at-t))[0];
 await registration.showNotification(near?.title||'학교 갈 시간이쿠나',{body:near?.body||'오늘 출발 시각을 확인해 보세요',icon:'icon.png',tag:'ku-alarm',renotify:true});
 try{await book(s)}catch{}
})));
addEventListener('notificationclick',e=>{e.notification.close();e.waitUntil((async()=>{
 const open=(await clients.matchAll({type:'window'}))[0];return open?open.focus():clients.openWindow('./');
})())});
