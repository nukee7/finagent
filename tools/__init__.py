"""All agent tools, grouped by owner.

    tools/shared/             used by several agents (identity, market cap, claims, pricing)
    tools/company_agent/      company research tools and the tool registry
    tools/mutual_fund_agent/  mutual fund tools (AMFI NAV)

Both an agent's own (independent) pipeline and the Portfolio Agent's delegated
workflows import tools from here, so there is one implementation of each tool.
"""
