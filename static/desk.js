let mode='qualified'
const tabs=document.querySelectorAll('[data-filter]')
for(const tab of tabs)tab.onclick=()=>{
  mode=tab.dataset.filter
  for(const t of tabs)t.setAttribute('aria-pressed',String(t===tab))
  filter()
}
const leads=[...document.querySelectorAll('details')],query=document.querySelector('#query'),state=document.querySelector('#state')
function filter(){
  let count=0
  for(const item of leads){
    const match=mode==='all'||mode===item.dataset.signal||(mode==='qualified'&&item.dataset.qualified==='yes')
    item.hidden=!match||(state.value!==''&&item.dataset.state!==state.value)||!item.textContent.toLowerCase().includes(query.value.toLowerCase())
    if(!item.hidden)count++
  }
  document.querySelector('#none').hidden=count>0
}
query.oninput=state.onchange=filter
filter()
