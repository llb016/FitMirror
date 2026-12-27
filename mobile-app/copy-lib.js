const fs = require('fs');
const path = require('path');
const src = path.join(__dirname, 'node_modules', 'html5-qrcode', 'html5-qrcode.min.js');
const dst = path.join(__dirname, 'www', 'html5-qrcode.min.js');
if (fs.existsSync(src)) {
  fs.copyFileSync(src, dst);
  console.log('copied html5-qrcode.min.js');
}
