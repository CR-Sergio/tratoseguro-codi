# Bounty connectors

Each folder here is a deliverable assigned to pey if it wins: `woocommerce/` (WordPress bounty) and
`shopify/` (Shopify bounty). They are CoDi checkout connectors, not escrow: each merchant uses their
own pey API key, so nobody collects on behalf of third parties.

Their server side is `backend/peyconnect/` (Python Lambdas in the same CDK app). The domain purity step of `pnpm py:check`
fails if it imports the escrow core (`trato`). The plugin code (PHP, JS) lives in these folders.
