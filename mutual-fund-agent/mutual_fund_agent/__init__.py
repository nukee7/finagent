"""Mutual Fund Agent — fund research specialist.

Works two ways, exactly like the Company Agent:
- delegated by the Portfolio Agent for a held fund, and
- called directly when the frontend mode is "mutual_fund".

It may itself delegate to the Company Agent for a named underlying holding.
"""
