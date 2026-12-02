"""Make `pytest` test the tree it was invoked beside.

`langaccess` is normally installed editable, and the `.pth` that install leaves behind points at
whichever checkout was installed. Without this file a `pytest` run inside a second copy of the
package imports the INSTALLED one, so the tests pass or fail on code the author is not editing.

The repository root is the parent of this file's parent, and `src/` beneath it is put FIRST on
`sys.path`, ahead of anything a `.pth` contributed. `test_the_import_is_the_tree_beside_these_tests`
below then fails loudly rather than silently if some future packaging change defeats it.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(_HERE), 'src')

if os.path.isdir(_SRC):
    # Ahead of the editable install's .pth, and ahead of any earlier copy already on the path.
    while _SRC in sys.path:
        sys.path.remove(_SRC)
    sys.path.insert(0, _SRC)


def repo_file(*parts):
    """A path to a file of the repository these tests came from, or None when it is not there.

    A test that reads README.md, or any other file that is not inside the package, is a test about
    the REPOSITORY. Run from a copy of `tests/` beside an installed wheel, which is how this suite
    is run against what users install, those files are absent, so the test skips and says which file
    it wanted.
    """
    p = os.path.join(os.path.dirname(_HERE), *parts)
    return p if os.path.exists(p) else None


def cli_argv():
    """The argument list that runs this package's command line in a subprocess.

    `python -m langaccess`, and never `python -m langaccess.cli` with the working directory set to
    `src`: that form lets the working directory decide which copy of the package runs, and fails
    against an installed wheel with `No module named langaccess`.
    """
    return [sys.executable, '-m', 'langaccess']


def cli_env(**extra):
    """The environment for that subprocess: this tree first when it is here, and nothing forced
    when it is not, so the installed package answers, which is the case the suite is run detached
    for. UTF-8 is set because the command line prints non-ASCII and a Windows console may use
    another code page."""
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    if os.path.isdir(os.path.join(_SRC, 'langaccess')):
        env['PYTHONPATH'] = _SRC + os.pathsep + env.get('PYTHONPATH', '')
    env.update(extra)
    return env


def test_the_import_is_the_tree_beside_these_tests():
    """The one test that has to run before the others are worth anything.

    Compares real paths, so a junction, a symlink or a drive-letter difference does not read as a
    mismatch when the file is the same file.
    """
    import langaccess

    imported = os.path.realpath(os.path.dirname(os.path.dirname(langaccess.__file__)))
    expected = os.path.realpath(_SRC)
    assert imported == expected, (
        'these tests are running against a different copy of langaccess than the one beside them.\n'
        '  imported: %s\n  expected: %s\n'
        'An editable install usually causes this. Run with PYTHONPATH set to the src directory '
        'above, or reinstall against this tree.' % (imported, expected)
    )
