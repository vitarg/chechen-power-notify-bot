import {defineConfig} from 'vite';

export default defineConfig(({command}) => ({
  // The same build is served at / and at the original /miniapp/ URL.
  base: command === 'build' ? './' : '/miniapp/',
  server: {
    proxy: {'/miniapp/api': 'http://127.0.0.1:8080'}
  }
}));
