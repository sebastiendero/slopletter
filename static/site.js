const find = document.querySelector('#finder')
document.querySelector('#search').onclick=()=>find.showModal()
find.querySelector('.close').onclick=()=>find.close()
document.addEventListener('keydown',e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault()
    find.showModal()
  }
})
const menu=document.querySelector('#menu'), mobile=document.querySelector('#mobile')
menu.onclick=()=>{
  mobile.hidden=!mobile.hidden
  menu.setAttribute('aria-expanded',String(!mobile.hidden))
}
document.querySelectorAll('a[href="#newsletter"]').forEach(link=>{
  const field=document.querySelector('.signup input')
  if(!field)link.href='/'+document.documentElement.lang+'/#newsletter'
  else link.onclick=()=>{if(!mobile.hidden)menu.click();field.focus()}
})
