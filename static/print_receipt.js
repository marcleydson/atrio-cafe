'use strict';
document.querySelectorAll('[data-print]').forEach(button=>{
  button.addEventListener('click',async()=>{
    const mode=button.dataset.print;
    document.body.dataset.printMode=mode;
    if(mode==='thermal'){
      const images=[...document.querySelectorAll('.thermal-document img')];
      await Promise.all(images.map(img=>img.decode().catch(()=>{})));
      if(images.some(img=>!img.complete||!img.naturalWidth)){
        document.body.dataset.printMode='text';
        alert('A imagem térmica não carregou. Use a impressão em texto ou tente novamente.');
        return;
      }
    }
    window.print();
  });
});
window.addEventListener('afterprint',()=>{delete document.body.dataset.printMode});
