import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa'
import { createRequire } from 'module'

const require = createRequire(import.meta.url)
const mesConfig = require('../mes.config.json')
const MES_SERVER = process.env.MES_SERVER_URL ?? 'http://localhost:8082'

function erpDetectPlugin(): Plugin {
  return {
    name: 'erp-detect',
    configureServer(server) {
      server.httpServer?.once('listening', async () => {
        try {
          const res = await fetch(`${MES_SERVER}/api/v1/erp/simulator/options`)
          if (res.ok) {
            const json = await res.json()
            const erpType = ((json.data?.erp_type) ?? 'unknown').toUpperCase()
            const label = erpType === 'SAP' ? '\x1b[34mSAP S/4HANA\x1b[0m'
                        : erpType === 'ORACLE' ? '\x1b[31mOracle Cloud\x1b[0m'
                        : erpType === 'MOCK' ? '\x1b[90mMock ERP\x1b[0m'
                        : `\x1b[33m${erpType}\x1b[0m`
            console.log(`\n  \x1b[1m⚙  ERP Simulator → ${label}\x1b[0m\n`)
          } else {
            console.log('\n  \x1b[33m⚠  ERP Simulator: server returned', res.status, '— is a simulator plugin enabled?\x1b[0m\n')
          }
        } catch {
          console.log('\n  \x1b[33m⚠  ERP Simulator: cannot reach MES server at', MES_SERVER, '\x1b[0m\n')
        }
      })
    },
  }
}

export default defineConfig({
  resolve: { dedupe: ['react', 'react-dom'] },
  plugins: [
    react(),
    tailwindcss(),
    erpDetectPlugin(),
    VitePWA({
      registerType: 'autoUpdate',
      injectRegister: 'auto',
      devOptions: {
        enabled: true,
      },
      includeAssets: ['vite.svg'],
      manifest: {
        name: 'MES AI ERP Simulator',
        short_name: 'MES ERP',
        description: 'ERP simulator client for MES AI',
        theme_color: '#111827',
        background_color: '#ffffff',
        display: 'standalone',
        start_url: '/',
        icons: [
          {
            src: 'icon-192x192.png',
            sizes: '192x192',
            type: 'image/png',
            purpose: 'any',
          },
          {
            src: 'icon-512x512.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'any',
          },
          {
            src: 'icon-512x512-maskable.png',
            sizes: '512x512',
            type: 'image/png',
            purpose: 'maskable',
          },
        ],
      },
    }),
  ],
  define: {
    __MES_VERSION__: JSON.stringify(mesConfig.mesVersion),
    __MES_RELEASE_DATE__: JSON.stringify(mesConfig.releaseDate),
  },
  server: {
    host: '0.0.0.0',
    port: 5174,
    proxy: {
      '/api': {
        target: MES_SERVER,
        changeOrigin: true,
      },
    },
  },
})
