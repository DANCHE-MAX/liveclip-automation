'use strict';
// Local CUA worker. Inject an authorized Chrome app binding from cua.getApp.
// No private HTTP endpoint, credentials, global select-all or plan action.
function index(ax,pattern) {
 const lines=ax.split('\n').filter(x=>pattern.test(x));
 if(lines.length!==1) throw Error('UI control ambiguous: '+pattern);
 return Number(lines[0].trim().match(/^\d+/)[0]);
}
function exactRow(ax,target) {
 if(!ax.includes('aavid='+target.account)||!ax.includes('ID：'+target.account))throw Error('Wrong account');
 if(!ax.includes('共 1 条记录'))throw Error('Search must contain exactly one record');
 const rows=ax.split(/(?=^\s*\d+ row\s*$)/m).filter(x=>x.includes('文本 ID：'+target.material_id+'\n'));
 if(rows.length!==1||!rows[0].includes('文本 '+target.filename+'\n'))throw Error('Wrong material identity');
 const row=rows[0].split(/^\s*\d+ 文本 共 /m)[0];
 return index(row,/复选框 0$/);
}
async function openDialog(app,target) {
 let ax=await app.getAXState({disableDiffing:true,emit:false});
 if(/文本 已选\d+个/.test(ax))throw Error('Clear existing selection first');
 await app.click(exactRow(ax,target));
 ax=await app.getAXState({disableDiffing:true,emit:false});
 if(!ax.includes('已选1个'))throw Error('Selection count mismatch');
 await app.click(index(ax,/按钮 添加标签$/));
 ax=await app.getAXState({disableDiffing:true,emit:false});
 if(!ax.includes('素材ID: '+target.material_id)||!ax.includes('素材名称'))throw Error('Dialog identity mismatch');
 return ax;
}
module.exports={index,exactRow,openDialog};
async function submitSearchedLabel(app,target) {
 let ax=await app.getAXState({disableDiffing:true,emit:false});
 const dialog=ax.slice(ax.indexOf('文本 批量添加标签'));
 if(!ax.includes('ID：'+target.account)||!dialog.includes('素材ID: '+target.material_id)||!dialog.includes('文本 '+target.filename+'\n'))throw Error('Dialog target changed');
 const count=dialog.match(/文本 已选\((\d+)\/10\)/);
 if(!dialog.includes('Value: 切片, Placeholder: 请输入标签名称搜索')||!count||Number(count[1])>=10)throw Error('Unknown/full label selection');
 const before=dialog.slice(dialog.indexOf('文本 已选(')).split('按钮 取消')[0].split('\n').filter(x=>/\d+ 文本 /.test(x)&&!x.includes('已选(')).map(x=>x.replace(/^.*?\d+ 文本 /,'')).filter(x=>x!=='暂无选项');
 if(before.length!==Number(count[1]))throw Error('Prior labels incomplete');
 await app.click(index(dialog,/复选框 0$/));
 ax=await app.getAXState({disableDiffing:true,emit:false});
 const selected=ax.slice(ax.indexOf('文本 批量添加标签'));
 if(!selected.includes('素材ID: '+target.material_id)||!selected.includes('文本 已选('+(Number(count[1])+1)+'/10)')||!selected.includes('文本 切片')||!before.every(label=>selected.slice(selected.indexOf('文本 已选(')).includes('文本 '+label+'\n')))throw Error('Label selection not verified');
 await app.click(index(selected,/按钮 确认$/));
 return await app.getAXState({disableDiffing:true,emit:false});
}
module.exports.submitSearchedLabel=submitSearchedLabel;
