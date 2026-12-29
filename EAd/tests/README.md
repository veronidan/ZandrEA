# REST server testing

## Native build testing
You can run a suite of automated tests in a native (Linux or Mac) build by running:

```
make test
```

The test suite is currently not comprehensive but additional tests are trivial to add. When run this way, the test suite starts up a native REST server daemon, runs the tests, then shuts down the daemon and cleans up temp files afterwards. (So don't run this if you already started your own REST server.)

## Manually running test scripts
Most of the test scripts can be run from a command prompt as well, as long as the REST server is running. Most of them use http://localhost:9876/ as the base URL for the REST API, which should work for both natively running REST daemon and the docker container in the standard development build.

You can adapt it if needed by setting environment variables:
```
export EA_BASEURL="http://localhost/api"
```
(This would use the port 80 interface provided by the docker proxy container.)

The `.js` scripts are javascript, intended to by run using NodeJS. The `.py` scripts are Python.

### Required Python modules
To run the python tests, you'll need to install `requests` and `python3-dateutil`:

```
python3 -m pip install requests python3-dateutil
```

### Test data files
Test data files are stored in the `testdata` directory.

There are also minimal test data sets for testing missing and invalid data point display.

### Simulated real time data
Use the script by setting options as desired and naming the a data (.csv) file. For example, to run the application through a .csv file of data recorded at a 60 s sampling rate faster-than-real-time( e.g., at 60X the actual rate), apply options as follows:
```
./ead-run-app-upon-csv.py --loop --time now --timestep 60 --interval 1 <data file name>.csv
```
