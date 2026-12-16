const passwordInput=document.getElementById('password');
document.getElementById('togglePassword').addEventListener('click',function(){
 const show=passwordInput.type==='password';passwordInput.type=show?'text':'password';
 this.textContent=show?'◎':'◉';this.setAttribute('aria-label',show?'Hide password':'Show password');
 this.title=show?'Hide password':'Show password';
});
document.getElementById('jswLoginForm').addEventListener('submit',async function(e){
 e.preventDefault();
 const button=document.getElementById('submitButton'),error=document.getElementById('error');
 button.disabled=true;button.textContent='Signing in…';error.textContent='';error.style.color='#b42332';
 try{
  const email=document.getElementById('username').value.trim();
  if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))throw new Error('Enter your registered JSW AD email ID.');
  const response=await fetch('/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',cache:'no-store',
   body:JSON.stringify({username:email,password:passwordInput.value})});
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail||'JSW authentication failed.');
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
 finally{button.disabled=false;button.textContent='↪  Sign In';}
});
