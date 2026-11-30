import {defineConfig} from 'vite';

export default defineConfig({
  base: '/miniapp/',
  server: {
    proxy: {'/miniapp/api': 'http://127.0.0.1:8080'}
  }
});
