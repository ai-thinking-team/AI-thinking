"""What the page shows as the problem: the function to write and its example inputs and outputs."""
import ast

from runner_service.harness import TEST_CATALOG


def _parameters(starter_code, function):
    """Parameter names from the starter code, or [] when it does not define the function."""
    try:
        tree = ast.parse(starter_code)
    except (SyntaxError, ValueError):
        return []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == function:
            return [argument.arg for argument in node.args.args]
    return []


def problem_statement(sample_test_ids, starter_code=''):
    """The examples come from the tests themselves, so they cannot disagree with the grading."""
    function = TEST_CATALOG[sample_test_ids[0]]['function']
    names = _parameters(starter_code, function)
    samples = []
    for test_id in sample_test_ids:
        test = TEST_CATALOG[test_id]
        values = [repr(value) for value in test['args']]
        if len(names) == len(values):
            values = [f'{name} = {value}' for name, value in zip(names, values)]
        samples.append({'id': test_id, 'input': '\n'.join(values), 'output': repr(test['expected'])})
    return {
        'function': f'{function}({", ".join(names)})' if names else function,
        'samples': samples,
    }
