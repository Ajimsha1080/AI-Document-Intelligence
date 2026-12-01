/** @type {import('next').NextConfig} */
// Read at build time. In Docker the backend is another container.
const backend = process.env.BACKEND_INTERNAL_URL || 'http://127.0.0.1:8000';

const nextConfig = {
  // Compression would buffer server-sent events
  compress: false,
  poweredByHeader: false,
  experimental: {
    proxyTimeout: 180_000,
    // Uploads go through the proxy: allow the backend's 25 MB limit plus form overhead
    proxyClientMaxBodySize: '30mb',
  },
  async rewrites() {
    return [{ source: '/api/v1/:path*', destination: `${backend}/api/v1/:path*` }];
  },
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'X-Frame-Options', value: 'DENY' },
          { key: 'Referrer-Policy', value: 'no-referrer' },
        ],
      },
    ];
  },
};

export default nextConfig;
