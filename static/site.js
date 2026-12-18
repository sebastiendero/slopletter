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

const testMcp = document.querySelector('#mcp-test-btn')
if (testMcp) {
  const output = document.querySelector('#mcp-test-out')
  const french = document.documentElement.lang === 'fr'
  testMcp.addEventListener('click', async () => {
    testMcp.disabled = true
    output.hidden = false
    output.textContent = french ? 'Connexion au serveur…' : 'Connecting to server…'
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 15000)
    try {
      const response = await fetch('/mcp', {
        method: 'POST',
        signal: controller.signal,
        headers: {'Content-Type': 'application/json', Accept: 'application/json, text/event-stream'},
        body: JSON.stringify({jsonrpc: '2.0', id: 1, method: 'tools/list', params: {}})
      })
      if (!response.ok) throw new Error('HTTP ' + response.status)
      const {result, error} = await response.json()
      if (error) throw new Error(error.message)
      if (!Array.isArray(result?.tools)) throw new Error(french ? 'Réponse invalide' : 'Invalid response')
      output.textContent = JSON.stringify(result.tools, null, 2)
    } catch (error) {
      output.textContent = (french ? 'Échec du test MCP — ' : 'MCP test failed — ') + error.message
    } finally {
      clearTimeout(timeout)
      testMcp.disabled = false
    }
  })
}
