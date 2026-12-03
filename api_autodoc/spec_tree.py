# Проверяет глубину и размеры структуры загруженной спецификации.
"""Ограничиваем структурную сложность перед обходом импортированных спецификаций."""

def validate_tree(value, ancestors=(), budget=None):
    """Отклоняем рекурсивные или разрастающиеся YAML-псевдонимы и некорректные структурные поля."""
    budget = [50000] if budget is None else budget
    budget[0] -= 1
    if budget[0] < 0 or len(ancestors) > 32:
        raise ValueError('OpenAPI слишком сложный: уменьшите вложенность или число узлов')
    if isinstance(value, (dict, list)):
        if id(value) in ancestors:
            raise ValueError('Рекурсивные YAML-якоря не поддерживаются; используйте $ref')
        branch = (*ancestors, id(value))
        for child in (value.values() if isinstance(value, dict) else value):
            validate_tree(child, branch, budget)
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        raise ValueError('OpenAPI должен содержать только JSON-совместимые значения')
