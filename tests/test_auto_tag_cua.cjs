const assert=require('node:assert/strict');
const {exactRow,index,submitSearchedLabel}=require('../scripts/tagging/auto_tag_cua.cjs');
const t={account:'1795124141125659',material_id:'123',filename:'clip.mp4'};
const ax='URL: aavid='+t.account+'\n2 文本 ID：'+t.account+'\n3 row\n 4 复选框 0\n 5 文本 clip.mp4\n 6 文本 ID：123\n7 文本 共 1 条记录\n';
assert.equal(exactRow(ax,t),4);assert.throws(()=>exactRow(ax,{...t,material_id:'999'}));assert.throws(()=>index('1 按钮 确认\n2 按钮 确认',/按钮 确认$/));
async function check(old){
 let clicks=[];let i=0;
 const header='1 文本 ID：'+t.account+'\n2 文本 批量添加标签\n3 文本 素材ID: 123\n4 文本 clip.mp4\n5 文本栏 Value: 切片, Placeholder: 请输入标签名称搜索\n';
 let frames=[header+'6 复选框 0\n7 文本 切片\n8 文本 已选('+old.length+'/10)\n'+old.map((x,j)=>(j+20)+' 文本 '+x+'\n').join('')+'30 按钮 取消\n31 按钮 确认\n',header+'6 复选框 1\n7 文本 切片\n8 文本 已选('+(old.length+1)+'/10)\n'+[...old,'切片'].map((x,j)=>(j+20)+' 文本 '+x+'\n').join('')+'30 按钮 取消\n31 按钮 确认\n','submitted'];
 const app={getAXState:async()=>frames[i++],click:async n=>clicks.push(n)};
 assert.equal(await submitSearchedLabel(app,t),'submitted');assert.deepEqual(clicks,[6,31]);
}
(async()=>{await check([]);await check(['旧标签']);console.log('5 CUA worker tests passed');})().catch(e=>{console.error(e);process.exitCode=1;});
