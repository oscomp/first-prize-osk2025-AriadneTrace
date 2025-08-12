from setuptools import setup, find_packages
 
setup(
    name="src",
    version="0.3.0",
    author="T202510558995561",
    author_email="",
 
    classifiers=[
        "Programming Language :: Python :: 3",
        "License :: OSI Approved :: Apache Software License",
        "Operating System :: OS Independent",
    ],
    
    
    include_package_data=True,
    packages=find_packages(exclude=["src"]),
    entry_points={
        "console_scripts": [
            "cuTracer = cuTracer.main:main"
        ]
    }
)