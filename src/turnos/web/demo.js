const DEMO_NOW="2026-12-03T19:24";
const DB=(()=>{const members=[{id:1,name:"Lucía Paredes",email:"lucia@tulipanes.test",role:"member",blocked:false},{id:2,name:"Marco Huamán",email:"marco@tulipanes.test",role:"member",blocked:false},{id:3,name:"Rosa Delgado",email:"rosa@tulipanes.test",role:"member",blocked:false},{id:4,name:"Iván Salas",email:"ivan@tulipanes.test",role:"member",blocked:true},{id:5,name:"Camila Rojas",email:"camila@tulipanes.test",role:"member",blocked:false},{id:9,name:"Administración",email:"admin@tulipanes.test",role:"admin",blocked:false}];
 const bookings=[];let id=1;const add=(m,court,d,h)=>bookings.push({id:id++,member:m,court,start:`${d}T${String(h).padStart(2,"0")}:00`});
 const day=(s,n)=>{const d=new Date(s+"T12:00Z");d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10)};
 for(const week of ["2026-11-30","2026-12-07"])for(let c=1;c<=3;c++)for(let n=0;n<7;n++)for(let h=8;h<23;h++){const k=(n*7+h*3+c*5)%11,peak=h>=18&&(n===1||n===3);if(peak?k!==0:(h>=18?k<4:k<2))add([2,3,5][k%3],c,day(week,n),h)}
 const free=(d,h,c)=>{const i=bookings.findIndex(b=>b.court===c&&b.start===`${d}T${String(h).padStart(2,"0")}:00`);if(i>=0)bookings.splice(i,1)};
 for(const[d,h]of[["2026-12-03",20],["2026-12-04",19],["2026-12-08",20],["2026-12-12",17]]){free(d,h,1);add(1,1,d,h)}
 add(1,2,"2026-11-27",20);for(const h of[8,9,10,11])free("2026-12-12",h,3);free("2026-12-09",19,1);free("2026-12-05",16,1);
 return{members,bookings,id,blocks:[{id:1,court:3,from:"2026-12-12T08:00",to:"2026-12-12T12:00",reason:"Mantenimiento de césped – Cancha 3"}],prices:[1,2,3].map(c=>({court:c,day:70,night:90}))}})();
let SESSION=null,TRIES=0;
async function demoApi(method,url,body){
 const u=new URL(url,"http://x"),p=u.pathname,q=u.searchParams,fail=(status,code,message)=>{throw{status,code,message}};
 const name=i=>DB.members.find(m=>m.id===i)?.name;
 const price=(c,h)=>DB.prices[c-1][h>=18?"night":"day"];
 const blocked=(c,s)=>DB.blocks.find(b=>b.court===c&&s>=b.from&&s<b.to);
 const monday=s=>{const d=new Date(s.slice(0,10)+"T12:00Z");d.setUTCDate(d.getUTCDate()-(d.getUTCDay()+6)%7);return d.toISOString().slice(0,10)};
 const hours=s=>(Date.parse(s+"Z")-Date.parse(DEMO_NOW+"Z"))/36e5;
 const check=(court,start,ignore)=>{if(blocked(court,start)||DB.bookings.some(b=>b.id!==ignore&&b.court===court&&b.start===start))fail(409,"SLOT_TAKEN","Otra persona reservó ese horario.");
  if(hours(start)<=0)fail(422,"PAST","Ese horario ya pasó.");
  if(DB.bookings.filter(b=>b.id!==ignore&&b.member===SESSION.id&&monday(b.start)===monday(start)).length>=3)fail(422,"WEEKLY_LIMIT","Ya tienes 3 reservas esta semana.")};
 if(p==="/api/auth/login"){if(++TRIES>5)fail(429,"TOO_MANY","Demasiados intentos.");const m=DB.members.find(x=>x.email===body.email);if(!m||body.password!=="demo1234")fail(401,"BAD_CREDENTIALS","Credenciales inválidas.");if(m.blocked)fail(403,"BLOCKED","Cuenta bloqueada.");TRIES=0;SESSION=m;return{user:{id:m.id,name:m.name,role:m.role}}}
 if(p==="/api/auth/logout"){SESSION=null;return{}}
 if(!SESSION)fail(401,"EXPIRED","Sesión caducada.");
 if(p==="/api/courts")return[1,2,3].map(id=>({id,name:"Cancha "+id}));
 if(p==="/api/availability"){const c=+q.get("court"),slots=[];for(let d=new Date(q.get("from")+"T12:00Z"),i=0;i<7;i++,d.setUTCDate(d.getUTCDate()+1))for(let h=8;h<23;h++){const start=`${d.toISOString().slice(0,10)}T${String(h).padStart(2,"0")}:00`,b=DB.bookings.find(x=>x.court===c&&x.start===start),bl=blocked(c,start);
   slots.push({start,end:start.slice(0,11)+String(h+1).padStart(2,"0")+":00",state:bl?"blocked":b?(b.member===SESSION.id?"mine":"booked"):"free",price:price(c,h),label:bl?.reason||(b&&SESSION.role==="admin"?name(b.member):undefined)})}return{slots}}
 if(p==="/api/bookings/mine")return DB.bookings.filter(b=>b.member===SESSION.id).sort((a,b)=>a.start.localeCompare(b.start)).map(b=>({...b,price:price(b.court,+b.start.slice(11,13))}));
 if(p==="/api/bookings"&&method==="POST"){check(body.court,body.start);DB.bookings.push({id:++DB.id,member:SESSION.id,court:body.court,start:body.start});return{}}
 let m=p.match(/^\/api\/bookings\/(\d+)$/);
 if(m){const b=DB.bookings.find(x=>x.id===+m[1]);if(!b||(b.member!==SESSION.id&&SESSION.role!=="admin"))fail(403,"FORBIDDEN","Sin permiso.");if(SESSION.role!=="admin"&&hours(b.start)<2)fail(409,"TOO_LATE","Faltan menos de 2 horas.");
  if(method==="DELETE")DB.bookings.splice(DB.bookings.indexOf(b),1);else{check(body.court,body.start,b.id);Object.assign(b,{court:body.court,start:body.start})}return{}}
 if(SESSION.role!=="admin")fail(403,"FORBIDDEN","Sin permiso.");
 if(/^\/api\/admin\/blocks\/\d+$/.test(p)&&method==="DELETE"){DB.blocks=DB.blocks.filter(b=>b.id!==+p.split("/").pop());return{}}
 if(p==="/api/admin/bookings")return DB.bookings.map(b=>({...b,name:name(b.member)})).sort((a,b)=>a.start.localeCompare(b.start));
 if(p==="/api/admin/blocks"){if(method==="POST")DB.blocks.push({id:DB.blocks.length+1,...body});return DB.blocks}
 if(p==="/api/admin/members"){if(method==="POST")DB.members.push({id:DB.members.length+10,role:"member",blocked:false,...body});if(method==="PATCH"&&body.blocked!=null)DB.members.find(x=>x.id===body.id).blocked=body.blocked;return DB.members.filter(x=>x.role==="member")}
 if(p==="/api/admin/prices"){if(method==="PUT")DB.prices=body;return DB.prices}
 fail(404,"NOT_FOUND","")
}
