.. -*- mode: rst -*-

************
Hacking MAAS
************


Coding style
============

MAAS uses linters for Python, Go and Bash code.

Run ``make lint`` to check for issues/errors and ``make format`` to
automatically reformat code.


Prerequisites
=============

Canonical Contributor Agreement
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

This step is only necessary if you intend to contribute your changes back to 
the upstream.

MAAS is developed on GitHub_, so you need a GitHub account to open pull
requests. Bugs are tracked on Launchpad_, so you also need a Launchpad account
if you want to report one.

Before your first contribution, you must sign the `Canonical Contributor License Agreement`_,
as Canonical cannot use your contribution without an explicit permission.

.. _GitHub: https://github.com/canonical/maas
.. _Launchpad: https://bugs.launchpad.net/maas
.. _`Canonical Contributor License Agreement`: https://canonical.com/legal/contributors


Dependencies
^^^^^^^^^^^^

You need Git_ to fetch the code. If you don't have it, install it::

    $ sudo apt install git

.. _Git: https://git-scm.com/

Then go into the directory where you want the code to reside and run::

    $ git clone https://github.com/canonical/maas.git && cd maas

MAAS depends on Postgres, isc-dhcp, bind9, and many other packages. To install
everything that's needed for running and developing MAAS, run::

    $ make install-dependencies

Careful: this will ``apt install`` many packages on your system, via
``sudo``. It may prompt you for your password.

This will install ``bind9``. As a result you will have an extra daemon
running. If you are a developer and don't intend to run BIND locally, you can
disable the daemon via ``sudo systemctl disable --now named``.

Python development dependencies are pulled automatically from `PyPI`_ in a
virtualenv located under ``.ve``.

.. _PyPI:
  https://pypi.org/


Git Workflow
^^^^^^^^^^^^

Changes are made in branches on your own fork and proposed as GitHub pull
requests.

First, fork the `MAAS repository <https://github.com/canonical/maas/fork>`_.
Then rename the origin remote to upstream and add your fork as the new origin.

::

    $ git remote rename origin upstream
    $ git remote add origin git@github.com:{github-username}/maas.git

Now you can make a branch and start making changes.

::

    $ git checkout -b new-branch

Once you have made the changes you want, you should commit and push the branch
to your origin.

::

    $ git commit -m "fix(network): correct VLAN parsing" -a
    $ git push -u origin new-branch

Now you can open a pull request from that branch against ``master`` in
``canonical/maas``.

Commit messages and pull request titles must follow `Conventional Commits`_.
CI checks the pull request title; the types and scopes it accepts are listed in
``.github/workflows/pr-metadata.yaml``. If you are fixing a bug, reference it in
the pull request description, for example ``Resolves LP: #2066936``.

.. _Conventional Commits: https://www.conventionalcommits.org/en/v1.0.0/

Once the branch has been merged and you're done with it, you can update your
git repository to remove the branch.

::

    $ git fetch upstream
    $ git checkout master
    $ git merge upstream/master
    $ git branch -D new-branch


Running tests
=============

To run the whole suite::

    $ make test

To run tests at a lower level of granularity, pass a path to `pytest`::

    $ ./bin/pytest src/tests/maasserver/api/test_api.py
    $ ./bin/pytest src/tests/maasserver/api/test_api.py::TestMAASAPIAnon

Most tests live under ``src/tests/``, mirroring the source package layout.
See `TESTING.md <TESTING.md>`_ for the available fixtures, pytest plugins and
conventions for new tests.

A small set of legacy tests cannot run in the main process and instead run
in dedicated legs via ``utilities/run-py-tests-ci``: the
``MAASTwistedRunTest``-based rack tests (which need the process free of the
always-on crochet reactor) and the Django-``TestCase``-based region tests
(which need ``MAAS_PREVENT_MIGRATIONS=1``).

The test runner is `pytest`_, so you can pass in options like ``-s``
(disable output capture). This option is essential when using ``pdb`` so
that stdout is not adulterated.

.. _pytest: https://docs.pytest.org/

.. Note::

   When running ``make test`` through ssh from a machine with locales
   that are not set up on the machine that runs the tests, some tests
   will fail with a ``MismatchError`` and an "unsupported locale
   setting" message. Running ``locale-gen`` for the missing locales or
   changing your locales on your workstation to ones present on the
   server will solve the issue.


Emitting JUnit XML
^^^^^^^^^^^^^^^^^^

Pass pytest's ``--junit-xml`` flag to write test results as `JUnit XML`_
for later analysis or reporting. ``utilities/run-py-tests-ci`` uses this
to produce one report per leg (``junit-pytest.xml``,
``junit-rack-legacy.xml``, ``junit-region-legacy.xml``).

.. _JUnit XML: https://docs.pytest.org/en/stable/how-to/output.html#creating-junitxml-format-files


Development MAAS server setup
=============================

Access to the database in the django application is configured in
``src/maasserver/djangosettings/development.py``.

The test suite sets up a development database cluster inside your branch. It
lives in the ``db`` directory, which gets created on demand. You'll want to
shut it down before deleting a branch; see below.

First, set up the project. This fetches all the required dependencies
and sets up some useful commands in ``bin/``::

    $ make


Development using the snap
==========================

If you want to interact with real machines or VMs, it's better to use the
snap. Instead of building a real snap, though, you can run

::

    $ make snap-tree

to create an unpacked snap in the ``dev-snap/tree`` directory. That has all the
contents of the snap, but it's in a plain directory instead of in a squashfs
image. Using a directory is better for testing, since you can change the files
in there and not rebuild the snap.

You can now install the snap:

::

    $ sudo snap try dev-snap/tree
    $ utilities/connect-snap-interfaces

Note that ``snap try`` is used instead of ``snap install``. The maas snap
should now be installed.

The latter command connects all the interfaces needed
for the snap to work. This is performed automatically by snapd when installing
the snap from the store, but is a manual step when installing via ``snap try``.

::

    $ snap list
    Name          Version                 Rev   Tracking  Publisher   Notes
    core          16-2.41                 7713  stable    canonical✓  core
    core18        20191001                1192  stable    canonical✓  base
    maas          2.7.0-8077-g.7e249fbe4  x1    -         -           try
    maas-cli      0.6.5                   13    stable    canonical✓  -
    snapd         2.41                    4605  stable    canonical✓  snapd

Next you need to initialize the snap, just like you would normally do:

::

    $ sudo maas init

And now you're ready to make changes to the code. After you've change
some source files and want to test them out, run the ``snap-tree-sync``
target again:

::

    $ make snap-tree-sync

You should now see that you files were synced to the ``dev-snap/tree``
directory. Restart the pebble service to use the synced code:

::

    $ sudo snap restart maas

VMs or even real machines can now PXE boot off your development snap.
But of course, you need to set up the networking first. If you want to
do some simple testing, the easiest is to create a networking in
virt-manager that has NAT, but doesn't provide DHCP. If the name of
the bridge that got created is `virbr1`, you can expose it to your
container as eth1 using the following config:

::

    eth1:
      name: eth1
      nictype: bridged
      parent: virbr1
      type: nic

Of course, you also need to configure that eth1 interface. Since MAAS is
the one providing DHCP, you need to give it a static address on the
network you created. For example::

    auto eth1
    iface eth1 inet static
      address 192.168.100.2
      netmask 255.255.255.0

Note that your LXD host will have the .1 address and will act as a
gateway for your VMs.


Creating sample data
^^^^^^^^^^^^^^^^^^^^

To create a local Postgres dabase tree (in the ``db/`` directory), run::

    $ make syncdb

In addition, it's possible to generate sample data in the database with::

    $ make sampledata

with an optional (``SAMPLEDATA_MACHINES=<n>`` parameter to specify how many
machines to generate).

The created database can be dumped via::

    $ make dumpdb

(optionally specifying ``DB_DUMP=filename.dump`` for the target file).

The resulting dump can then be imported into a different PostgreSQL server for
MAAS to use.

With maas-test-db, this can be done with the following::

   $ sudo cp maasdb.dump /var/snap/maas-test-db/common
   $ sudo snap run --shell maas-test-db.psql \
     -c 'db-dump restore $SNAP_COMMON/maasdb.dump maassampledata'

and then updating the MAAS configuration to use the new db by editing
``/var/snap/maas/current/regiond.conf`` to point to the new database, and
restarting the snap.

If an external postgres is used a command similar to the following one can be
used to restore the database::

   pg_restore \
     --clean \
     --if-exists \
     --no-owner \
     --no-privileges \
     --role maas \
     --disable-triggers \
     -d maassampledata maasdb.dump

You can review generated data::

    $ sudo maas-test-db.psql

If you don't like an interactive ``psql`` prompt, you can connect via socket
using other tools like `pgcli`_::

    $ sudo pgcli -h /var/snap/maas-test-db/common/postgres/sockets -U postgres

.. _pgcli: https://www.pgcli.com/install


Database information
====================

MAAS uses Alembic_ to manage changes to the database schema.

.. _Alembic: https://alembic.sqlalchemy.org/

Be sure to have a look at the Alembic documentation before you make any change.

Changing the schema
^^^^^^^^^^^^^^^^^^^

MAAS used Django to manage migrations until 3.6. Until Django is fully removed from the codebase you'll have to change the
Django model as well as the domain models and the tables in the service layer.

If you have to change a Django model (i.e. a change to a file in
``src/<application>/models/*.py``), then you have to change the `src/maasservicelayer/db/tables.py` and
`src/maasservicelayer/models/*py` accordingly. Also, you'll have to craft a new Alembic migration under
`src/maasservicelayer/db/alembic`.

You can scaffold a new alembic migration by running::

    $ python3 -m alembic -c src/maasservicelayer/db/alembic/alembic.ini -x db_url="postgresql+asyncpg://<username>:<password>@localhost/<maasdb>" revision -m "my new migration" --sql

You can autogenerate a new alembic migration by running::

    $ python3 -m alembic -c src/maasservicelayer/db/alembic/alembic.ini -x db_url="postgresql+asyncpg://<username>:<password>@localhost/<maasdb>" revision --autogenerate -m "my new migration"

If you are using maas-test-db::

    $ python3 -m alembic -c src/maasservicelayer/db/alembic/alembic.ini -x db_url="postgresql+asyncpg://postgres@/maasdb?host=/var/snap/maas-test-db/common/postgres/sockets" revision --autogenerate -m "my new migration"

To apply that migration, run::

    $ make syncdb

If you're developing using the snap, you can run::

    $ sudo snap run --shell maas.pebble -c "maas-region dbupgrade"

to run pending migrations.


Performing data migration
^^^^^^^^^^^^^^^^^^^^^^^^^

If you need to perform data migration, very much in the same way, you will need to run add a new Alembic migration.

Triggers
---------------------------

- **Before 3.7:**
  Triggers and views were deleted before migrations ran and recreated afterward.

- **From 3.7 onward:**
  Triggers and views are created as part of the initial Alembic migrations.

  - Running a data migration inside an Alembic migration can **fire triggers automatically**.
  - Since triggers can impact performance, you **must** take extra precautions.

.. important::

   Each Alembic migration runs within a single transaction.
   You **MUST** check for existing triggers on the table that you are going to change and disable triggers at the start of your migration and re-enable them if needed at the end.

Example
-------

If you need to perform a data migration on the ``maasserver_node`` table, your migration should look like this:

.. code-block:: python

   op.execute("ALTER TABLE maasserver_node DISABLE TRIGGER ALL;")
   op.execute(...)  # perform your data migration on `maasserver_node`
   op.execute("ALTER TABLE maasserver_node ENABLE TRIGGER ALL;")

Examining the database manually
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you need to get an interactive ``psql`` prompt, you can use `dbshell`_::

    $ bin/maas-region dbshell

.. _dbshell: https://docs.djangoproject.com/en/dev/ref/django-admin/#dbshell

You can use the ``\dt`` command to list the tables in the MAAS database. You
can also execute arbitrary SQL. For example:::

    maasdb=# select system_id, hostname from maasserver_node;
                     system_id                 |      hostname
    -------------------------------------------+--------------------
     node-709703ec-c304-11e4-804c-00163e32e5b5 | gross-debt.local
     node-7069401a-c304-11e4-a64e-00163e32e5b5 | round-attack.local
    (2 rows)


Viewing SQL queries during tests
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Only for the legacy maasserver, if you need to view the SQL queries that are performed during a test, the
`LogSQL` fixture can be used to output all the queries during the test.::

    from maasserver.testing.fixtures import LogSQL
    self.useFixture(LogSQL())

Sometimes you need to see where in the code that query was performed.::

    from maasserver.testing.fixtures import LogSQL
    self.useFixture(LogSQL(include_stacktrace=True))


Temporal Workflows
===================

This section outlines how to configure Temporal to view and develop temporal
workflows in MAAS.

Viewing Workflows
^^^^^^^^^^^^^^^^^^

Prerequisites
-------------

- The MAAS development environment setup and running, as outlined in the
  `MAAS-dev GitHub repository <https://github.com/canonical/maas-dev-setup>`_.
- Docker installed on your host, i.e. outside your LXD container. Docker won't
  work if running in a lxd container, so it needs to run on your host. If it's
  not installed, the easiest installation is as a
  `snap <https://snapcraft.io/install/docker/ubuntu>`_. 
- `Go <https://golang.org/dl/>`_ installed on your host machine: 
  ::

    sudo apt update
    sudo apt install golang-go


UI configuration
-----------------

1. Ensure your maas environment is running. 
2. On your **host** machine, copy your TLS certificates and keys from your container
   to your host. Assuming the container name is ``maas-dev``:
   ::
    
    cd ~/path_to_repos/maas/
    lxc file pull -r maas-dev/var/snap/maas/current/certificates ./.dev-certificates/
   
3. Verify you've copied over ``cacerts.pem``, ``cluster.key``, and ``cluster.pem``:
   ::

    ls -la ./.dev-certificates/certificates/

4. Navigate to utilities and run the ui, making sure to specify the MAAS IP address: 
   ::

    cd utilities
    sudo ./run_temporal_ui <maas_ip_address> # e.g. 10.10.0.20

5. Access the temporal UI on your browser at http://localhost:8080 to verify
   the setup. You should see a list of workflows that have run.


Codec Server configuration
--------------------------

The Codec Server is a separate service used to encode and decode data handled in
your Workflow Execution. It allows you to observe and interact with workflows during
development. Read more about it in the
`docs <https://docs.temporal.io/production-deployment/data-encryption>`_.

To run the Codec Server:

1. ON YOUR MACHINE: clone this repository https://git.launchpad.net/~maas-committers/maas/+git/temporalio-maas-codecserver
2. ON THE REGION: extract the MAAS secret from one of the regions from 
   ``/var/snap/maas/common/maas/secret``

3. ON YOUR MACHINE: in the codecserver directory, ``go run main.go --key <SECRET> --port 8090``
4. The terminal process will be blocked when the codec server is running.

Running Workflows
^^^^^^^^^^^^^^^^^^

Prerequisites
-------------

- Install the `Temporal CLI <https://docs.temporal.io/cli/setup-cli>`_ on your
  host machine.
- Start the codec server as described above, so that workflow inputs and results
  are encrypted and decoded.


Run
---

- On your host machine, in the same directory as your certificates, run the following
  specifying the MAAS IP, workflow, and parameters. This example evaluates an
  existing tag, so use the ID and definition of a tag in your MAAS:
  ::

        MAAS_IP=10.10.0.20
        WF_NAME=tag-evaluation
        PARAMS='{"tag_id": 1, "tag_definition": "//node"}'

        temporal workflow execute \
            --address $MAAS_IP:5271 \
            --tls-ca-path cacerts.pem \
            --tls-cert-path cluster.pem \
            --tls-key-path cluster.key \
            --tls-server-name maas \
            --codec-endpoint http://127.0.0.1:8090 \
            --task-queue region \
            --type $WF_NAME \
            --input "$PARAMS"


Security hardening
==================

CSP inline script hash management
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

When upgrading the Furo documentation theme or other components that emit
inline scripts, the Content-Security-Policy hash in the hardened nginx
config may need regeneration. See
``src/maasserver/templates/http/CSP-INLINE-SCRIPTS.md`` for background
(FIPS/STIG rationale) and the step-by-step regeneration procedure.

