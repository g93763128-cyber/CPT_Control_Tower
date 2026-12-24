const passwordInput=document.getElementById('password');
const loginButton=document.getElementById('submitButton');
const loginError=document.getElementById('error');
let ldapEnabled=false;
let authConfigLoaded=false;
loginButton.disabled=true;
loginButton.textContent='Checking sign-in…';
fetch('/api/auth/config',{credentials:'same-origin',cache:'no-store'})
 .then(r=>{
  if(!r.ok)throw new Error('Sign-in configuration request failed.');
  return r.json();
 })
 .then(cfg=>{
  if(!cfg||!['ldap','local'].includes(cfg.authProvider)||typeof cfg.ldapEnabled!=='boolean')
   throw new Error('Sign-in configuration response is invalid.');
  ldapEnabled=Boolean(cfg.ldapEnabled);
  const banner=document.getElementById('ldapBanner');
  const userLabel=document.getElementById('usernameLabel');
  const passLabel=document.getElementById('passwordLabel');
  const userInput=document.getElementById('username');
  if(ldapEnabled){
   if(banner)banner.hidden=false;
   if(userLabel)userLabel.textContent='JSW AD Email ID';
   if(passLabel)passLabel.textContent='System / AD Password';
   if(userInput)userInput.placeholder='Enter your JSW email address';
  }else{
   if(banner)banner.hidden=true;
   if(userLabel)userLabel.textContent='Email ID';
   if(passLabel)passLabel.textContent='Password';
  }
  authConfigLoaded=true;
  loginButton.disabled=false;
  loginButton.textContent='↪  Sign In';
 }).catch(()=>{
  loginError.textContent='Sign-in configuration could not be loaded. Please refresh or contact IT.';
   loginButton.textContent='Sign-in unavailable';
 });

document.getElementById('togglePassword').addEventListener('click',function(){
 const show=passwordInput.type==='password';passwordInput.type=show?'text':'password';
 this.textContent=show?'◎':'◉';this.setAttribute('aria-label',show?'Hide password':'Show password');
 this.title=show?'Hide password':'Show password';
});
async function readLoginResponse(response){
 const contentType=(response.headers.get('content-type')||'').toLowerCase();
 let data=null;
 if(contentType.includes('json')){
  try{data=await response.json();}
  catch(e){if(response.ok)throw new Error('Sign-in service returned an invalid response. Contact IT.');}
 }
 if(!response.ok){
  if(data&&typeof data.detail==='string')throw new Error(data.detail);
  if(response.status===504)throw new Error('Sign-in service timed out. Please retry; if it continues, contact IT.');
  if(response.status>=500)throw new Error(`Sign-in service is unavailable (HTTP ${response.status}). Please retry or contact IT.`);
  throw new Error(`Sign-in failed (HTTP ${response.status}). Check your credentials or contact IT.`);
 }
 if(!data||typeof data!=='object')throw new Error('Sign-in service returned an invalid response. Contact IT.');
 return data;
}
document.getElementById('jswLoginForm').addEventListener('submit',async function(e){
 e.preventDefault();
 const button=loginButton,error=loginError;
 button.disabled=true;button.textContent='Signing in…';error.textContent='';error.style.color='#b42332';
 try{
  const email=document.getElementById('username').value.trim();
  if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))throw new Error(ldapEnabled?'Enter your registered JSW AD email ID.':'Enter your registered email ID.');
  const response=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',cache:'no-store',
   body:JSON.stringify({username:email,password:passwordInput.value})});
  const data=await readLoginResponse(response);
  if(data.accessAssigned===false){
   error.style.color='#137547';
   error.textContent=data.message||'JSW authentication successful. Application access is pending administrator assignment.';
   passwordInput.value='';
   return;
  }
  if(data.authenticated===true && data.user){
   window.location.replace('/');
   return;
  }
  throw new Error('Authentication response was incomplete. Please contact the administrator.');
 }catch(err){error.textContent=err.message||'Unable to sign in. Please try again.';}
 finally{button.disabled=!authConfigLoaded;button.textContent=authConfigLoaded?'↪  Sign In':'Checking sign-in…';}
});
