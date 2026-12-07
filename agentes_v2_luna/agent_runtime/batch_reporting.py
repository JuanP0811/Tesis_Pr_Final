"""Métricas de cumplimiento sin diagnósticos ni contenido de herramientas."""

P1_ROLES = ('metrics', 'logs', 'traces', 'k8s', 'rca')


def ranking_metrics(result):
    return dict(candidate_count=len(result.get('diagnosis', {}).get('ranking', [])),
                forced_roles=[role for role, run in result['agent_runs'].items()
                              if run['forced'] and role in P1_ROLES])


def compliance_summary(items, method):
    """items corresponde al último intento de cada ejecución, no a reintentos."""
    return dict(candidate_count_distribution={str(n): sum(i.get('candidate_count') == n for i in items)
                                               for n in range(4)},
                forced_by_role={role: sum(role in i.get('forced_roles', []) for i in items)
                                for role in P1_ROLES} if method == 'p1' else {})
