// Original 雾港 sketch, rendered once on demand. Omit scattered specks
// and film grain so they cannot be confused with small model features.
export function drawMist() {
  const paper=document.createElement('canvas'),r=1.5,w=1600,h=940;
  paper.width=w*r;paper.height=h*r;
  const c=paper.getContext('2d');c.scale(r,r);
  let seed=23701;
  const rnd=()=>((seed=Math.imul(seed,1664525)+1013904223|0)>>>0)/4294967296;
  const rand=(a,b)=>a+rnd()*(b-a);
  function rect(x,y,dx,dy,color){c.fillStyle=color;c.fillRect(x,y,dx,dy)}
  function path(arr){c.beginPath();c.moveTo(arr[0],arr[1]);for(let i=2;i<arr.length;i+=2)c.lineTo(arr[i],arr[i+1])}
  function line(coords,clr,lw=1){path(coords);c.strokeStyle=clr;c.lineWidth=lw;c.stroke()}
  function poly(coords,clr){path(coords);c.closePath();c.fillStyle=clr;c.fill()}
  function ramp(g,css){css.forEach((color,i)=>g.addColorStop(i/(css.length-1),color));return g}
  function grad(x,y,u,v,...clrs){return ramp(c.createLinearGradient(x,y,u,v),clrs)}
  function mist(x,y,s,clr){const g=ramp(c.createRadialGradient(x,y,0,x,y,s),[clr,clr.slice(0,7)+'00']);rect(x-s,y-s,s*2,s*2,g)}
  function txt(x,y,t,f,color,sp=0){c.save();c.fillStyle=color;c.font=f;c.letterSpacing=sp+'px';c.fillText(t,x,y);c.restore()}
  function scoped(fn){c.save();fn();c.restore()}
  function halftone(x,y,w,h,s,alpha){
    c.fillStyle=alpha;
    for(let i=0;i<w;i+=s)for(let j=0;j<h;j+=s)rect(x+i,y+j,1.1,1.1,alpha);
  }
  const indigo='#386c95';
  function truss(a,b,d,e,width,n,clr,sw=1){
    line([...a,...b],clr,width);line([...d,...e],clr,width*.67);
    const val=(p,q,t)=>[p[0]+(q[0]-p[0])*t,p[1]+(q[1]-p[1])*t];
    for(let j=0;j<n;j++){
      const p=val(a,b,j/n),q=val(d,e,j/n),v=val(a,b,(j+1)/n),u=val(d,e,(j+1)/n);
      line([...p,...q,...v],clr,sw);line([...p,...u],clr,.64*sw);
    }
  }
  function city(base,op,scale){
    scoped(()=>{
      c.globalAlpha=op;
      for(let x=-30;x<w;){
        const dy=(rand(20,132)+Math.cos(x*.009)*37)*scale,bw=rand(14,63)*scale,y=base-dy;
        const col=rnd()>.5?'#9eb3c2':'#8397ac';
        rect(x,y,bw,dy,col);rect(x+bw*.64,y+4,bw*.36,dy-4,'#778e9f');
        rect(x+3,y-7,bw*.55,7,col);
        if(rnd()>.46){
          rect(x+bw/3,y-50,1,50,col);rect(x+bw/3+4,y-28,1,28,col);
          rect(x+bw/3-2,y-42,7,3,col);
        }
        for(let j=8;j<dy;j+=7){
          if(rnd()>.37)rect(x+4,y+j,bw*.36,rand(1,2),'#c1d1da');
          rect(x+bw*.74,y+j,3,2,'#b8cbda');
        }
        x+=bw+rand(0,4);
      }
    });
  }
  function tower(x,y,s,flip){
    scoped(()=>{
      c.translate(x,y);c.scale(flip*s,s);
      const light='#d7e2e9',mid='#bbcbd6',shade='#95a7b3';
      poly([-110,30,-80,-100,36,-110,42,72,-100,66],mid);
      rect(-45,-214,65,301,light);rect(0,-214,24,301,mid);rect(-50,-219,75,7,shade);
      rect(-36,-254,34,36,mid);rect(-28,-265,14,12,shade);
      for(let j=0;j<5;j++)rect(-41+j*10,-220-rand(62,131),1.1,132,shade);
      for(let j=-208;j<40;j+=11){
        rect(-31,j,19,2,'#acbdc5');rect(2,j,20,3,shade);
        if(j%2)rect(-42,j,4,13,'#f1f5f7');
      }
      for(const [xx,yy,k] of [[-102,-130,36],[-71,-156,24],[46,-103,25],[69,-77,114],[-169,-39,63]]){
        rect(xx,yy,k,100-yy,light);rect(xx+k*.65,yy,k*.35,100-yy,shade);
        rect(xx-5,yy-4,k+10,5,mid);rect(xx+5,yy-17,k*.43,16,mid);
        for(let z=yy+7;z<85;z+=6){rect(xx+2,z,k*.58,1.4,shade)}
      }
      line([-70,63,-16,-116,14,-116,80,53],shade,8);
      truss([-91,-132],[106,-132],[-91,-116],[106,-116],2,13,shade,1.6);
      rect(-14,-196,1,120,'#fff');rect(-33,-100,54,182,mid);
      for(let k=0;k<3;k++)rect(-65+k*12,-20,6,92,shade);
      line([-75,0,0,-222,84,7],shade,1);
    });
  }
  function aqueduct(y,step,height,depth){
    const base=c.createLinearGradient(0,y,0,y+height);
    base.addColorStop(0,'#a0b3c2');base.addColorStop(1,'#f3f8f9');
    for(let j=-2;j<w/step+2;j++){
      const x=j*step;
      for(const offset of [depth,0]){
        const u=x+offset;
        c.beginPath();c.moveTo(u,y+height);c.lineTo(u,y);c.lineTo(u+step,y);c.lineTo(u+step,y+height);
        c.lineTo(u+step*.87,y+height);c.lineTo(u+step*.87,y+step*.75);
        c.bezierCurveTo(u+step*.87,y+step*.16,u+step*.13,y+step*.16,u+step*.13,y+step*.75);
        c.lineTo(u+step*.13,y+height);c.closePath();c.fillStyle=offset?base:'#d2dce2';c.fill();
      }
      rect(x-2,y+20,5,9,'#a8b8c4');
      rect(x-3,y+height*.67,step*.14,2,'#bdcdd6');
    }
    rect(0,y-5,w,7,'#adbfcd');rect(0,y-10,w,5,'#eef4f7');
    for(let j=0;j<w;j+=12)rect(j,y-18,.8,10,'#96abba');
    rect(0,y-18,w,.8,'#96abba');
  }
  function seabird(x,y,a,s,col){
    scoped(()=>{c.translate(x,y);c.rotate(a);c.scale(s,s);
    c.beginPath();c.moveTo(-28,-12);c.quadraticCurveTo(-20,-12,-12,-5);c.lineTo(-2,-2);c.lineTo(2,-3);
    c.quadraticCurveTo(8,-12,26,-16);c.lineTo(11,-8);c.lineTo(4,0);c.lineTo(0,3);c.lineTo(-3,1);
    c.quadraticCurveTo(-16,-3,-18,-8);c.closePath();c.fillStyle=col;c.fill()});
  }
  function harbor(){
    rect(0,0,w,h,grad(0,0,0,940,'#e3eaf0','#e0ebf2','#f9faf9','#e5edf3','#fff'));
    for(let i=0;i<110;i++)mist(rand(0,w),rand(0,h),rand(30,260),'#ffffff72');
    scoped(()=>{
      c.globalAlpha=.48;
      for(let j=0;j<20;j++)line([1112+j*36,0,1112+j*36,492],'#87a1b65e',.85);
      for(let j=0;j<14;j++)line([914,18+j*36,w,18+j*36],'#91b2cd65',.85);
      rect(1403,0,1,420,'#a4bcd877');
      txt(915,307,'K','350px Times New Roman','#ffffffc9');
    });
    city(529,.26,1.55);city(552,.24,.77);
    scoped(()=>{
      c.globalAlpha=.62;tower(1469,496,1.22,1);tower(1302,502,.58,-1);
      c.globalAlpha=.43;tower(106,535,.66,-1);
      c.globalAlpha=.32;
      truss([-20,211],[1400,381],[-20,263],[1400,395],5,37,'#8da0ab',2.4);
      truss([-20,236],[1400,388],[-20,277],[1400,399],2,31,'#728998',1.7);
      rect(40,260,4,270,'#91a5af');
      line([231,536,257,306,285,306,342,530],'#9babb4',11);
      truss([1220,469],[1670,292],[1220,487],[1670,320],4,21,'#577487',1.5);
      line([1320,461,1660,309],'#fafaff',4);
      for(let k=0;k<13;k++)line([1515,185,1540+k*14,344-k*5],'#658096',.65);
    });
    rect(0,165,w,520,grad(0,165,0,685,'#ffffff00','#fff4','#e6eef444','#f5fafa','#f8fbff'));
    mist(345,289,454,'#ffffffeb');mist(939,450,590,'#ffffffd9');
    scoped(()=>{c.globalAlpha=.33;halftone(0,346,1600,254,5,'#8ca7b6b3')});
    scoped(()=>{c.globalAlpha=.49;c.translate(0,-20);aqueduct(672,64,364,5)});
    scoped(()=>{c.globalAlpha=.67;c.translate(-34,112);aqueduct(625,137,372,15)});
    rect(0,606,1600,334,grad(0,606,0,940,'#ffffff00','#dbe8ee66','#ffffffa1'));
    mist(850,793,420,'#ffffffee');mist(70,907,320,'#ffffffc5');
    scoped(()=>{
      c.globalAlpha=.8;
      for(const [x,y,f,s] of [[1150,166,.28,.8],[1198,201,-.27,.51],[1239,149,.05,.34],[1096,126,-.43,.46],[1130,210,-.03,.33],[335,334,.14,.36]])seabird(x,y,f,s,'#697b87a8');
      c.globalAlpha=.44;line([0,569,1600,569],'#126cb1',1.3);line([309,295,309,757],'#3570a8',1);
      for(let j=-12;j<=8;j++)rect(309,569+j*21,j%4===0?17:6,.85,'#25639f');
      line([1520,69,1520,309],'#316eac',1.3);
      for(let j=0;j<6;j++)rect(1515,110+38*j,10,1,indigo);
      line([0,797,1600,658],'#718ca7',.65);
      line([410,928,749,51],'#667790',.55);
      poly([0,570,711,575,531,588],'#f7fbff');
      poly([1118,569,1441,940,144,940,1420,936],'#fff');
    });
    txt(240,563,'X — AXIS','10px Georgia','#265687',1.8);
    for(let i=0;i<52;i++)mist(rand(0,w),rand(330,760),rand(4,53),'#ffffffbf');
  }

  harbor();
  return paper;
}
