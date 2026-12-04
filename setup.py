import os
from glob import glob

from setuptools import setup

package_name = 'dvx_delivery'


def tree(folder):
    """Every file under dvx_delivery/<folder>, relative to the package, for package_data."""
    base = os.path.join(package_name, folder)
    out = []
    for root, _, files in os.walk(base):
        for f in files:
            out.append(os.path.relpath(os.path.join(root, f), package_name))
    return out


setup(
    name=package_name,
    version='1.0.0',
    packages=[package_name],
    package_data={package_name: tree('web') + tree('data')},
    include_package_data=True,
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml', 'README.md']),
        ('share/' + package_name + '/launch', glob('launch/*.py')),
        ('share/' + package_name + '/config', glob('config/*')),
        ('share/' + package_name + '/worlds', glob('worlds/*.sdf')),
    ],
    install_requires=['setuptools'],
    zip_safe=False,
    maintainer='DVX Team',
    maintainer_email='dvx.delivery@example.com',
    description='DVX Delivery: a delivery app front end for a ROS 2 robot',
    license='Apache-2.0',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'server = dvx_delivery.server:main',
            'fake_robot = dvx_delivery.fake_robot:main',
            'sim_robot = dvx_delivery.sim_robot:main',
        ],
    },
)
