import {defineConfig} from 'vite';

export default defineConfig(({command}) => ({
  // Relative assets work at the public root and under /miniapp/ locally.
  base: command === 'build' ? './' : '/miniapp/',
  server: {
    proxy: {'/miniapp/api': 'http://127.0.0.1:8080'}
  }
}));
